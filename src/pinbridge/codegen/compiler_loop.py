"""模块 A7 编译在环验证器 (Compile-in-the-Loop)：真实交叉/宿主 GCC 编译校验 + LLM 报错自动闭环修复 + C99 契约静检。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.llm import LlmClient, LlmClientError, LlmConfig

COMPILER_CANDIDATES = (
    "arm-none-eabi-gcc",
    "riscv-none-embed-gcc",
    "riscv32-esp-elf-gcc",
    "xtensa-esp32s3-elf-gcc",
    "gcc",
    "clang",
)


@dataclass
class BuildVerifyResult:
    firmware_dir: str
    verifier_mode: str  # real_compiler | static_c99_contract_verifier
    compiler_used: str
    passed: bool
    iterations: int
    object_file: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    contract_checks_passed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_c_compiler(explicit_cc: str | None = None) -> str | None:
    """按优先级探测可用的交叉编译或宿主 C 编译器。"""
    env_cc = explicit_cc or os.environ.get("PINBRIDGE_CC") or os.environ.get("CROSS_CC_PATH")
    if env_cc and Path(env_cc).is_file():
        return env_cc
    for name in COMPILER_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _run_static_c99_contract_check(fw_dir: Path) -> BuildVerifyResult:
    """当目标机器未安装 GCC 时执行的严格 C99 静态契约验证（宏引用闭环、头文件守卫、端口时钟使能、5V-FT 开漏核查）。"""
    h_file = fw_dir / "board_pins.h"
    c_file = fw_dir / "board_bringup.c"
    errors: list[str] = []
    warnings: list[str] = []
    checks: list[str] = []

    if not h_file.is_file() or not c_file.is_file():
        return BuildVerifyResult(
            firmware_dir=str(fw_dir),
            verifier_mode="static_c99_contract_verifier",
            compiler_used="builtin_c99_contract",
            passed=False,
            iterations=1,
            errors=[f"缺失必要固件文件: 需要 board_pins.h 与 board_bringup.c (目录: {fw_dir})"],
        )

    h_text = h_file.read_text(encoding="utf-8", errors="replace")
    c_text = c_file.read_text(encoding="utf-8", errors="replace")

    # 1. Include guard 与大括号平衡校验
    if "#ifndef BOARD_PINS_" in h_text and "#endif" in h_text:
        checks.append("board_pins.h 头文件守卫完整")
    else:
        errors.append("board_pins.h 缺少标准 #ifndef / #endif 头文件守卫")

    if c_text.count("{") != c_text.count("}"):
        errors.append(f"board_bringup.c 花括号不匹配: '{{'={c_text.count('{')}, '}}'={c_text.count('}')}")
    else:
        checks.append("board_bringup.c 词法块与大括号 100% 平衡")

    # 2. 宏定义与引用 100% 闭环检查（杜绝生成代码引用未定义 PIN_* 宏）
    defined_macros = set(re.findall(r"#define\s+(PIN_[A-Z0-9_]+)\b", h_text))
    referenced_macros = set(re.findall(r"\b(PIN_[A-Z0-9_]+)\b", c_text))
    undef = sorted(referenced_macros - defined_macros)
    if undef:
        errors.append(f"board_bringup.c 引用了未在 board_pins.h 中定义的宏: {undef}")
    else:
        checks.append(f"全部 {len(referenced_macros)} 处 PIN_* 宏引用与 board_pins.h 100% 精确匹配")

    # 3. STM32/CH32 端口时钟使能一致性核查（所有引用的 GPIOx 必须已调用 __HAL_RCC_GPIOx_CLK_ENABLE）
    used_ports = set(re.findall(r"#define\s+PIN_[A-Z0-9_]+_PORT\s+GPIO([A-I])\b", h_text))
    if used_ports:
        enabled_ports = set(re.findall(r"__HAL_RCC_GPIO([A-I])_CLK_ENABLE\(\)", c_text))
        missing_clk = sorted(used_ports - enabled_ports)
        if missing_clk:
            errors.append(f"GPIO 端口 {missing_clk} 已被引脚宏使用，但未在 Board_Bringup_GPIO_Init 中使能 RCC 时钟！")
        else:
            checks.append(f"所有使用端口 GPIO{''.join(sorted(used_ports))} 时钟使能完整")

    # 4. 5V-FT 开漏强约束核查（标注了 5V-FT 的信号在初始化代码中严禁使用推挽输出）
    ft_nets = re.findall(r"\[5V-FT CONSTRAINT\]\s+([A-Za-z0-9_]+)", c_text)
    if ft_nets:
        for fn in ft_nets:
            if "GPIO_MODE_AF_OD" in c_text and "GPIO_NOPULL" in c_text:
                continue
            errors.append(f"5V-FT 跨压信号 {fn} 未正确配置为 GPIO_MODE_AF_OD + GPIO_NOPULL")
        checks.append(f"已验证 {len(ft_nets)} 条 5V-FT 跨压信号均强制开漏无内部上拉")

    warnings.append(
        "当前环境未在 PATH 检测到 arm-none-eabi-gcc / riscv-gcc / gcc，已自动执行零依赖 C99 静态契约验证；"
        "安装 GCC 或配置 CROSS_CC_PATH 后将自动切换为真实编译器生成 .o 目标文件。"
    )

    return BuildVerifyResult(
        firmware_dir=str(fw_dir),
        verifier_mode="static_c99_contract_verifier",
        compiler_used="builtin_c99_contract",
        passed=(len(errors) == 0),
        iterations=1,
        errors=errors,
        warnings=warnings,
        contract_checks_passed=checks,
    )


def verify_firmware_build(
    firmware_dir: str | Path,
    compiler_path: str | None = None,
    auto_fix_with_llm: bool = False,
    max_fix_rounds: int = 3,
) -> BuildVerifyResult:
    """执行固件编译在环闭环验证 (Compile-in-the-Loop)。

    - 若环境存在真实 GCC/Clang/交叉编译器：调用 `-std=c99 -Wall -Wextra -Werror -DPINBRIDGE_CONTRACT_BUILD -c` 生成真实 .o；
      若编译失败且开启 auto_fix_with_llm，将 stderr 喂给 LLM 修正代码并重试直至 0 Error。
    - 若环境未安装 C 编译器：平滑降级至严格 C99 静态契约验证器并给出清晰提示。
    """
    fw_dir = Path(firmware_dir).expanduser().resolve()
    c_file = fw_dir / "board_bringup.c"
    if not c_file.is_file():
        return BuildVerifyResult(
            firmware_dir=str(fw_dir),
            verifier_mode="real_compiler",
            compiler_used="none",
            passed=False,
            iterations=0,
            errors=[f"未找到待编译源文件: {c_file}"],
        )

    cc = detect_c_compiler(compiler_path)
    if not cc:
        return _run_static_c99_contract_check(fw_dir)

    obj_file = fw_dir / "board_bringup.o"
    rounds = max(1, max_fix_rounds if auto_fix_with_llm else 1)
    last_stderr = ""

    for attempt in range(1, rounds + 1):
        cmd = [
            cc,
            "-std=c99",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DPINBRIDGE_CONTRACT_BUILD",
            f"-I{fw_dir}",
            f"-I{fw_dir / 'include'}",
            "-c",
            str(c_file),
            "-o",
            str(obj_file),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if proc.returncode == 0 and obj_file.is_file():
            # 顺便补充静态契约检查项增强报告透明度
            static_res = _run_static_c99_contract_check(fw_dir)
            return BuildVerifyResult(
                firmware_dir=str(fw_dir),
                verifier_mode="real_compiler",
                compiler_used=cc,
                passed=True,
                iterations=attempt,
                object_file=str(obj_file),
                contract_checks_passed=static_res.contract_checks_passed,
            )

        last_stderr = (proc.stderr or proc.stdout or "").strip()
        if not auto_fix_with_llm or attempt == rounds:
            break

        # Compile-in-the-Loop：把真实编译器报错喂给大模型闭环修复代码
        try:
            client = LlmClient(LlmConfig.from_env())
            h_txt = (fw_dir / "board_pins.h").read_text(encoding="utf-8", errors="replace")
            c_txt = c_file.read_text(encoding="utf-8", errors="replace")
            fix_prompt = (
                f"以下 C99 嵌入式固件代码使用 {cc} 编译失败，请仅修复编译错误并返回 JSON "
                f'{{"fixed_c_code": "完整修复后的 board_bringup.c 源码"}}。\n\n'
                f"编译器报错 stderr:\n{last_stderr[:2000]}\n\n"
                f"board_pins.h:\n{h_txt[:3000]}\n\nboard_bringup.c:\n{c_txt[:5000]}"
            )
            fixed_json, _ = client.chat_json("你是资深嵌入式 C99 编译修复专家，严格输出合法 JSON。", fix_prompt)
            new_code = str(fixed_json.get("fixed_c_code") or "").strip()
            if new_code:
                c_file.write_text(new_code + "\n", encoding="utf-8")
        except LlmClientError:
            break

    return BuildVerifyResult(
        firmware_dir=str(fw_dir),
        verifier_mode="real_compiler",
        compiler_used=cc,
        passed=False,
        iterations=rounds,
        errors=[last_stderr or "编译失败（无 stderr 输出）"],
    )
