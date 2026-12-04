"""PinBridge-Agent 命令行入口。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from pinbridge import __version__

DEFAULT_WIN_LCEDA_PATHS = (
    Path("C:/Program Files/lceda-pro/lceda-pro.exe"),
    Path("D:/Program Files/lceda-pro/lceda-pro.exe"),
)

# 国内版客户端为 lceda-pro，国际版为 easyeda-pro；其余名称用于兼容旧版/社区脚本。
CLI_CANDIDATES = ("lceda-pro", "easyeda-pro", "lceda-cli", "easyeda-cli", "lceda")


def _load_dotenv_if_exists(env_path: Path) -> dict[str, str]:
    """轻量读取本地 .env 文件（不依赖第三方库），仅用于环境自检。"""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    # utf-8-sig 兼容 Windows 编辑器可能写入的 BOM，避免首行配置被忽略。
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _get_config(key: str, dotenv_values: dict[str, str]) -> str:
    return os.environ.get(key) or dotenv_values.get(key, "")


def _find_eda_cli(configured_path: str) -> str | None:
    """定位嘉立创 EDA CLI：显式配置 > PATH > Windows 默认安装路径。"""
    if configured_path:
        candidate = Path(configured_path).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            for name in CLI_CANDIDATES:
                for suffix in ("", ".exe"):
                    exe = candidate / f"{name}{suffix}"
                    if exe.is_file():
                        return str(exe)

    for name in CLI_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found

    for win_path in DEFAULT_WIN_LCEDA_PATHS:
        if win_path.exists():
            return str(win_path)
    return None


def _probe_eda_cli(cli_path: str) -> tuple[bool, bool, str]:
    """调用 `<cli> doctor`，返回 (探测成功, 编辑器已连接, 说明)。"""
    try:
        completed = subprocess.run(
            [cli_path, "doctor"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, False, f"无法执行 doctor：{exc}"

    stdout = (completed.stdout or "").strip() or (completed.stderr or "").strip()
    if not stdout:
        return False, False, f"doctor 无输出（exit code {completed.returncode}）"

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        # 兼容客户端在 JSON 之前输出日志的情况。
        json_line = next(
            (line for line in reversed(stdout.splitlines()) if line.strip().startswith("{")),
            "",
        )
        try:
            payload = json.loads(json_line)
        except json.JSONDecodeError:
            return False, False, "doctor 输出不是合法 JSON，请确认客户端版本 >= 4.1.60"

    if not isinstance(payload, dict) or payload.get("ok") is not True:
        message = ""
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            message = str(error.get("message", "")).strip()
        return False, False, f"doctor 返回失败：{message or '未知错误'}"

    value = payload.get("value")
    if not isinstance(value, dict):
        return True, False, "CLI 可用（未返回编辑器状态）"

    endpoint = value.get("endpoint") or "(未知端点)"
    version = value.get("bridgeVersion") or "unknown"
    if value.get("connected") is True:
        version_text = "版本匹配" if value.get("versionMatch") else "版本未确认"
        return True, True, f"已连接编辑器（版本={version}，endpoint={endpoint}，{version_text}）"
    return True, False, f"CLI 可用，但编辑器未运行（版本={version}，endpoint={endpoint}）"


def cmd_doctor(_args: argparse.Namespace) -> int:
    """检查本地 Python、环境变量与嘉立创 EDA CLI 就绪状态。"""
    print(f"PinBridge-Agent v{__version__} 环境自检\n" + "=" * 40)

    # 1. Python 版本检查
    py_ver = sys.version_info
    py_ok = py_ver >= (3, 10)
    status_py = "[OK]" if py_ok else "[FAIL]"
    print(f"{status_py} Python 版本: {py_ver.major}.{py_ver.minor}.{py_ver.micro} (要求 >= 3.10)")

    # 2. .env 配置检查
    env_file = Path.cwd() / ".env"
    dotenv_values = _load_dotenv_if_exists(env_file)
    if env_file.is_file():
        print(f"[OK] 配置文件: 已找到 {env_file}")
    else:
        print("[WARN] 配置文件: 未找到 .env（可复制 .env.example 为 .env 后填写）")

    # 3. 嘉立创 EDA CLI (lceda-pro / easyeda-pro) 路径与端点实时检测
    cli_path = _get_config("LCEDA_CLI_PATH", dotenv_values).strip()
    detected_cli = _find_eda_cli(cli_path)

    if detected_cli:
        print(f"[OK] 嘉立创 EDA CLI 路径: {detected_cli}")
        probe_ok, connected, probe_detail = _probe_eda_cli(detected_cli)
        status_cli = "[OK]" if (probe_ok and connected) else "[WARN]"
        print(f"{status_cli} EDA CLI doctor: {probe_detail}")
    else:
        print(
            "[WARN] 嘉立创 EDA CLI: 未检测到，请安装嘉立创 EDA 专业版 V4.1.60+"
            "（国内版 lceda-pro / 国际版 easyeda-pro），或在 .env 中配置 LCEDA_CLI_PATH"
        )

    # 4. 大模型 API Key 检查
    api_key = _get_config("LLM_API_KEY", dotenv_values)
    model_name = _get_config("LLM_MODEL", dotenv_values) or "(未设置)"
    if api_key and api_key != "your_api_key_here":
        print(f"[OK] LLM 配置: 已配置 API Key，当前模型 = {model_name}")
    else:
        print(f"[WARN] LLM 配置: 尚未填写有效的 LLM_API_KEY（当前模型 = {model_name}）")

    print("=" * 40)
    return 0 if py_ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pinbridge",
        description="PinBridge-Agent：面向 STM32 与 ESP32-S3 的嘉立创 EDA 软硬协同闭环 AI 助手",
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", help="可用子命令")

    doctor_parser = subparsers.add_parser("doctor", help="检查本地 Python、LLM 与嘉立创 EDA CLI 环境")
    doctor_parser.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
