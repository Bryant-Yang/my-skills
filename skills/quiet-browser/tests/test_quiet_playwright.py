"""Offline tests. All browser and Playwright calls are mocked."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import quiet_playwright as qp


class PlaywrightTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.task = self.root / "task.py"
        self.task.write_text('def run(page): page.get_by_text("ok").click()')
        stack.enter_context(patch.dict(os.environ, {"SECRET_TOKEN": "private"}, clear=True))
        self.gate = stack.enter_context(patch.object(qp.quiet_browser, "gate", return_value=None))
        self.err = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.start = MagicMock()
        self.launch = self.start.return_value.__enter__.return_value.chromium.launch
        self.browser = self.launch.return_value
        self.context = self.browser.new_context.return_value
        self.driver = stack.enter_context(
            patch.object(qp, "driver", return_value=(self.start, Path("/shell")))
        )

    def invoke(self):
        return qp.main([str(self.task)])

    def test_gate_and_env_prevent_launch(self):
        self.gate.return_value = "macOS-service-denied"
        self.assertEqual(self.invoke(), 2)
        self.gate.return_value = None
        for name in (
            "PWDEBUG",
            "PW_TEST_CONNECT_WS_ENDPOINT",
            "PLAYWRIGHT_BROWSERS_PATH",
            "NODE_OPTIONS",
        ):
            with patch.dict(os.environ, {name: "private"}):
                self.assertEqual(self.invoke(), 2)
        self.assertNotIn("private", self.err.getvalue())
        self.driver.assert_not_called()

    def test_pinned_cache_only(self):
        manifest = self.root / "browsers.json"
        manifest.write_text(
            json.dumps({"browsers": [{"name": "chromium-headless-shell", "revision": "12"}]})
        )
        with (
            patch.object(Path, "home", return_value=self.root),
            patch.object(qp.platform, "machine", return_value="arm64"),
        ):
            build = self.root / "Library/Caches/ms-playwright/chromium_headless_shell-12"
            shell = build / "chrome-headless-shell-mac-arm64/chrome-headless-shell"
            shell.parent.mkdir(parents=True)
            (build / "INSTALLATION_COMPLETE").touch()
            shell.symlink_to(sys.executable)
            with self.assertRaises(FileNotFoundError):
                qp.headless_shell(manifest)
            shell.unlink()
            shell.touch(mode=0o700)
            self.assertEqual(qp.headless_shell(manifest), shell.resolve())

    def test_browser_and_context(self):
        self.assertEqual(self.invoke(), 0)
        self.launch.assert_called_once_with(
            executable_path="/shell",
            headless=True,
            chromium_sandbox=True,
            args=["--mute-audio"],
            env={},
        )
        self.browser.new_context.assert_called_once_with(accept_downloads=False)
        self.context.new_page.return_value.get_by_text.assert_called_once_with("ok")
        self.context.close.assert_called_once()
        self.browser.close.assert_called_once()

    def test_failure_cleanup_without_replay(self):
        self.task.write_text('def run(page): raise AssertionError("private")')
        with self.assertRaises(AssertionError) as result:
            self.invoke()
        qp.report_error(type(result.exception), result.exception, None)
        self.assertIn("AssertionError", self.err.getvalue())
        self.launch.assert_called_once()
        self.context.close.assert_called_once()
        self.browser.close.assert_called_once()
        self.assertNotIn("private", self.err.getvalue())

    def test_context_failure(self):
        self.browser.new_context.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.browser.close.assert_called_once()

    def test_sync_wrapper_cannot_return_unexecuted_work(self):
        for check in ("async def check(): pass", "def check(): yield 1", "async def check(): yield 1"):
            self.task.write_text(check + "\ndef run(page): return check()")
            with self.assertRaisesRegex(TypeError, "synchronously"):
                self.invoke()
        self.assertEqual(self.context.close.call_count, 3)
        self.assertEqual(self.browser.close.call_count, 3)

    def test_reject_invalid_tasks_and_missing_engine(self):
        for code in ("pass", "async def run(page): pass", "def run(page): yield page"):
            self.task.write_text(code)
            self.assertEqual(self.invoke(), 2)
        self.driver.side_effect = FileNotFoundError()
        self.assertEqual(self.invoke(), 2)
        self.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
