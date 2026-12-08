"""嘉立创 EDA 专业版客户端 CLI (lceda-pro / easyeda-pro) 会话桥接封装。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

DEFAULT_WIN_PATHS = (
    Path("C:/Program Files/lceda-pro/lceda-pro.exe"),
    Path("D:/Program Files/lceda-pro/lceda-pro.exe"),
)


class LcedaCliError(RuntimeError):
    """嘉立创 EDA CLI 调用或前置状态异常（用于清晰的异常拦截与降级回退）。"""


class LcedaBridge:
    """封装 lceda-pro 子进程 JSON 管道通信、模式检查与 JS API 调用。"""

    def __init__(self, cli_path: str | None = None, default_timeout_s: int = 60) -> None:
        self.cli_path = self._resolve_cli_path(cli_path)
        self.default_timeout_s = default_timeout_s

    @staticmethod
    def _resolve_cli_path(explicit_path: str | None = None) -> str:
        env_path = explicit_path or os.environ.get("LCEDA_CLI_PATH", "").strip()
        if env_path:
            if Path(env_path).is_file():
                return env_path
            raise LcedaCliError(f"配置的 LCEDA_CLI_PATH 不存在: {env_path}")

        for binary in ("lceda-pro", "easyeda-pro"):
            found = shutil.which(binary)
            if found:
                return found

        for candidate in DEFAULT_WIN_PATHS:
            if candidate.is_file():
                return str(candidate)

        raise LcedaCliError(
            "未检测到嘉立创 EDA 专业版 CLI (lceda-pro / easyeda-pro)。"
            "请安装 v4.1.60+ 桌面客户端，或在 .env 中设置 LCEDA_CLI_PATH。"
        )

    def run_subcommand(self, args: list[str], timeout_s: int | None = None) -> dict[str, Any]:
        """通过子进程标准输出管道执行 lceda-pro 子命令并解析 JSON 返回值。"""
        cmd = [self.cli_path, *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s or self.default_timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise LcedaCliError(f"lceda-pro 命令执行超时 ({args[0]}): {exc}") from exc
        except OSError as exc:
            raise LcedaCliError(f"无法启动 lceda-pro 进程: {exc}") from exc

        raw = (proc.stdout or proc.stderr or "").strip()
        if not raw:
            raise LcedaCliError(f"lceda-pro {' '.join(args[:2])} 未返回任何 JSON 输出 (exit={proc.returncode})")

        # 取最后一个有效 JSON 行，兼容偶发前置日志输出
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        for candidate in reversed(lines):
            if candidate.startswith("{") and candidate.endswith("}"):
                try:
                    data = json.loads(candidate)
                    return data
                except json.JSONDecodeError:
                    continue

        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LcedaCliError(f"无法解析 lceda-pro 返回的 JSON: {raw[:300]}") from exc

    def doctor(self) -> dict[str, Any]:
        res = self.run_subcommand(["doctor"], timeout_s=15)
        if not res.get("ok"):
            raise LcedaCliError(f"lceda-pro doctor 检查未通过: {res.get('error') or res}")
        return res.get("value") or {}

    def query_mode(self) -> dict[str, Any]:
        """查询客户端当前运行模式（须为 HALF_OFFLINE 或 OFFLINE 才允许读写本地 .eprj3）。"""
        doc = self.doctor()
        res = self.run_subcommand(["mode", "query"], timeout_s=15)
        if not res.get("ok"):
            raise LcedaCliError(f"查询运行模式失败: {res.get('error') or res}")
        val = res.get("value") or {}
        mode = str(val.get("mode", "")).upper()
        if mode == "ONLINE":
            if not doc.get("connected"):
                # 客户端未启动时 mode query 可能默认回落为 ONLINE，提示先启动桌面客户端或让 open 自动拉起
                val["warning"] = "嘉立创 EDA 客户端尚未运行，已允许后续 open 按已保存配置启动并复核。"
                return val
            raise LcedaCliError(
                "检测到嘉立创 EDA 客户端当前处于「在线模式 (ONLINE)」，不支持本地 .eprj3 文件系统接口。"
                "请在客户端「设置 → 系统设置 → 常规 → 运行模式」切换为「半离线模式」并重启客户端。"
            )
        return val

    def list_sessions(self) -> list[dict[str, Any]]:
        res = self.run_subcommand(["session", "list"], timeout_s=15)
        if not res.get("ok"):
            raise LcedaCliError(f"获取会话列表失败: {res.get('error') or res}")
        val = res.get("value")
        return val if isinstance(val, list) else []

    def open_project(self, eprj3_path: str | Path, headless: bool = True, wait_ready_s: int = 25) -> str:
        """打开指定 .eprj3 工程、轮询等待工程树挂载就绪并返回 session_id。"""
        posix_path = Path(eprj3_path).expanduser().resolve().as_posix()
        res = self.run_subcommand(
            ["open", "--path", posix_path, "--headless", "true" if headless else "false"],
            timeout_s=90,
        )
        if not res.get("ok"):
            raise LcedaCliError(f"打开工程失败 ({posix_path}): {res.get('error') or res}")
        val = res.get("value") or {}
        session_id = str(val.get("sessionId") or val.get("session") or val.get("id") or "").strip()
        if not session_id and isinstance(val, str):
            session_id = val.strip()
        if not session_id:
            raise LcedaCliError(f"lceda-pro open 未返回有效 sessionId: {res}")

        # 渲染器窗口创建后异步加载 .eprj3，需等待 getCurrentProjectInfo() 非空后再执行修改脚本
        deadline = time.monotonic() + wait_ready_s
        while time.monotonic() < deadline:
            time.sleep(1.5)
            try:
                info = self.invoke_js(
                    session_id,
                    "return await eda.dmt_Project.getCurrentProjectInfo();",
                    timeout_ms=8000,
                )
                if isinstance(info, dict) and info.get("uuid") and info.get("data"):
                    return session_id
            except LcedaCliError:
                continue

        self.close_session(session_id, destroy=True)
        raise LcedaCliError(f"等待工程加载就绪超时 ({wait_ready_s}s): {posix_path}")

    def close_session(self, session_id: str, destroy: bool = True) -> dict[str, Any]:
        """关闭指定 CLI 会话，防止残留无头窗口。"""
        args = ["session", "close", "--session", session_id]
        if destroy:
            args.append("--destroy")
        res = self.run_subcommand(args, timeout_s=30)
        return res

    def invoke_js(self, session_id: str, js_code: str, timeout_ms: int = 60000) -> Any:
        """在指定客户端会话中执行扩展 API JavaScript 代码并校验 ok 字段。"""
        timeout_s = max(15, int(timeout_ms / 1000) + 10)
        res = self.run_subcommand(
            [
                "invoke",
                "--session",
                session_id,
                "--ext-uuid",
                "eda",
                "--timeout",
                str(timeout_ms),
                "--code",
                js_code,
            ],
            timeout_s=timeout_s,
        )
        if not res.get("ok"):
            raise LcedaCliError(f"EDA 扩展脚本执行失败: {res.get('error') or res}")
        return res.get("value")
