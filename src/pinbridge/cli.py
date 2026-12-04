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


def _load_dotenv_if_exists(env_path: Path) -> dict[str, str]:
    """轻量读取本地 .env 文件（不依赖第三方库），仅用于环境自检。"""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _get_config(key: str, dotenv_values: dict[str, str]) -> str:
    return os.environ.get(key) or dotenv_values.get(key, "")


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
    cli_path = _get_config("LCEDA_CLI_PATH", dotenv_values)
    detected_cli: str | None = None
    if cli_path and Path(cli_path).exists():
        detected_cli = cli_path
    else:
        for candidate in ("lceda-pro", "easyeda-pro"):
            found = shutil.which(candidate)
            if found:
                detected_cli = found
                break
        if not detected_cli:
            for win_path in DEFAULT_WIN_LCEDA_PATHS:
                if win_path.exists():
                    detected_cli = str(win_path)
                    break

    lceda_ok = False
    if detected_cli:
        print(f"[OK] 嘉立创 EDA CLI 路径: {detected_cli}")
        try:
            proc = subprocess.run(
                [detected_cli, "doctor"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            raw = (proc.stdout or proc.stderr or "").strip()
            doc = json.loads(raw) if raw else {}
            if doc.get("ok"):
                val = doc.get("value") or {}
                ver = val.get("bridgeVersion", "unknown")
                ep = val.get("endpoint", "unknown")
                conn = val.get("connected", False)
                conn_tag = "已连接运行中客户端" if conn else "未连接窗口（执行任务时可通过 lceda-pro open 启动会话）"
                print(f"[OK] lceda-pro doctor: 版本={ver}, endpoint={ep}, 状态={conn_tag}")
                lceda_ok = True
            else:
                print(f"[WARN] lceda-pro doctor 返回异常: {raw[:200]}")
        except Exception as exc:
            print(f"[WARN] 调用 lceda-pro doctor 失败: {exc}")
    else:
        print("[WARN] 嘉立创 EDA CLI: 未检测到 lceda-pro，请安装 v4.1.60+ 客户端并在 .env 配置 LCEDA_CLI_PATH")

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
