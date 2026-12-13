"""CLI smoke tests that do not require a real EDA installation."""

from __future__ import annotations

import unittest
from contextlib import redirect_stdout
from io import StringIO

from pinbridge import cli


class CliSmokeTests(unittest.TestCase):
    def test_version_exits_zero(self) -> None:
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(StringIO()):
            cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)

    def test_help_exits_zero(self) -> None:
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(StringIO()):
            cli.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_no_command_returns_zero(self) -> None:
        with redirect_stdout(StringIO()):
            self.assertEqual(cli.main([]), 0)


if __name__ == "__main__":
    unittest.main()
