"""pinbridge doctor 的 CLI 探测逻辑测试。"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pinbridge import cli


def _completed(payload: dict, returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=["lceda-pro", "doctor"],
        returncode=returncode,
        stdout=json.dumps(payload),
        stderr="",
    )


class FindEdaCliTests(unittest.TestCase):
    def test_prefers_configured_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "lceda-pro.exe"
            exe.write_text("", encoding="utf-8")
            self.assertEqual(cli._find_eda_cli(str(exe)), str(exe))

    def test_accepts_configured_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "easyeda-pro.exe"
            exe.write_text("", encoding="utf-8")
            self.assertEqual(cli._find_eda_cli(tmp), str(exe))

    def test_finds_official_client_on_path(self) -> None:
        expected = r"C:\Program Files\lceda-pro\lceda-pro.exe"

        def fake_which(name: str) -> str | None:
            return expected if name == "lceda-pro" else None

        with mock.patch("pinbridge.cli.shutil.which", side_effect=fake_which):
            self.assertEqual(cli._find_eda_cli(""), expected)

    def test_returns_none_when_missing(self) -> None:
        with mock.patch("pinbridge.cli.shutil.which", return_value=None):
            self.assertIsNone(cli._find_eda_cli(""))


class ProbeEdaCliTests(unittest.TestCase):
    def test_connected_editor(self) -> None:
        payload = {
            "ok": True,
            "value": {
                "endpoint": "JLCEDAProf126dbc1",
                "connected": True,
                "versionMatch": True,
            },
        }
        with mock.patch("pinbridge.cli.subprocess.run", return_value=_completed(payload)):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertTrue(ok)
        self.assertTrue(connected)
        self.assertIn("已连接编辑器", detail)
        self.assertIn("版本匹配", detail)

    def test_editor_not_running(self) -> None:
        payload = {"ok": True, "value": {"endpoint": "JLCEDAProf126dbc1", "connected": False}}
        with mock.patch("pinbridge.cli.subprocess.run", return_value=_completed(payload)):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertTrue(ok)
        self.assertFalse(connected)
        self.assertIn("编辑器未运行", detail)

    def test_missing_value(self) -> None:
        payload = {"ok": True}
        with mock.patch("pinbridge.cli.subprocess.run", return_value=_completed(payload)):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertTrue(ok)
        self.assertFalse(connected)
        self.assertIn("未返回编辑器状态", detail)

    def test_error_envelope(self) -> None:
        payload = {"ok": False, "error": {"code": "EXECUTION_ERROR", "message": "boom"}}
        with mock.patch("pinbridge.cli.subprocess.run", return_value=_completed(payload, 1)):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertFalse(ok)
        self.assertFalse(connected)
        self.assertIn("boom", detail)

    def test_invalid_json(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["lceda-pro", "doctor"],
            returncode=0,
            stdout="not json",
            stderr="",
        )
        with mock.patch("pinbridge.cli.subprocess.run", return_value=completed):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertFalse(ok)
        self.assertFalse(connected)
        self.assertIn("不是合法 JSON", detail)

    def test_empty_output(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["lceda-pro", "doctor"],
            returncode=1,
            stdout="",
            stderr="",
        )
        with mock.patch("pinbridge.cli.subprocess.run", return_value=completed):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertFalse(ok)
        self.assertFalse(connected)
        self.assertIn("无输出", detail)
        self.assertIn("exit code 1", detail)

    def test_json_after_log_lines(self) -> None:
        payload = {
            "ok": True,
            "value": {
                "endpoint": "JLCEDAProf126dbc1",
                "connected": True,
                "versionMatch": False,
            },
        }
        completed = subprocess.CompletedProcess(
            args=["lceda-pro", "doctor"],
            returncode=0,
            stdout="[log] probing editor...\n" + json.dumps(payload),
            stderr="",
        )
        with mock.patch("pinbridge.cli.subprocess.run", return_value=completed):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertTrue(ok)
        self.assertTrue(connected)
        self.assertIn("版本未确认", detail)

    def test_timeout(self) -> None:
        with mock.patch(
            "pinbridge.cli.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="lceda-pro", timeout=15),
        ):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertFalse(ok)
        self.assertFalse(connected)
        self.assertIn("无法执行 doctor", detail)

    def test_os_error(self) -> None:
        with mock.patch(
            "pinbridge.cli.subprocess.run",
            side_effect=OSError("permission denied"),
        ):
            ok, connected, detail = cli._probe_eda_cli("lceda-pro")
        self.assertFalse(ok)
        self.assertFalse(connected)
        self.assertIn("无法执行 doctor", detail)
        self.assertIn("permission denied", detail)


class LoadDotenvTests(unittest.TestCase):
    def test_utf8_bom_is_stripped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                '\ufeffLCEDA_CLI_PATH="C:\\tools\\lceda-pro.exe"\n',
                encoding="utf-8",
            )
            values = cli._load_dotenv_if_exists(env_file)
        self.assertEqual(values["LCEDA_CLI_PATH"], r"C:\tools\lceda-pro.exe")


if __name__ == "__main__":
    unittest.main()
