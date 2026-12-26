import asyncio
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ego_mcp as ego


class EgoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        flag = patch.object(ego, "SETUP", Path(tmp.name) / "store" / "blocked")
        flag.start()
        self.addCleanup(flag.stop)

    def test_optional_app_and_dangling_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "ego lite.app/Contents"
            cli, app = root / "Helpers/ego-browser", root / "MacOS/ego lite"
            with patch.object(ego, "CLI", cli), patch.object(ego.subprocess, "run") as ps:
                cli.parent.mkdir(parents=True)
                cli.symlink_to("missing")
                self.assertEqual(ego.status(), "missing")
                ps.assert_not_called()
                cli.unlink()
                app.parent.mkdir()
                for f in (cli, cli.with_name("ego-browser-mcp"), app):
                    f.touch(mode=0o700)
                ps.return_value.stdout = os.fsencode(app) + b" Helper\n"
                self.assertEqual(ego.status(), "closed")
                ps.return_value.stdout = os.fsencode(app) + b"\n"
                self.assertEqual(ego.status(), "ready")
                ego.pause_setup()
                self.assertEqual(ego.status(), "setup-required")
                ps.side_effect = PermissionError()
                self.assertEqual(ego.status(), "unknown")

    def test_never_launch_when_unavailable(self):
        with patch.object(ego, "_serve") as run, patch.object(sys, "stderr", io.StringIO()):
            for state in ("closed", "missing", "unknown", "setup-required"):
                with patch.object(ego, "status", return_value=state):
                    self.assertEqual(ego.main(), 2)
            run.assert_not_called()

    def exchange(
        self,
        states,
        result="status=completed exit_code=0",
        body="quiet-started-mock\nOK\nquiet-finished-mock",
    ):
        self.sent = []

        async def mock_stdio():
            reader, writer = asyncio.StreamReader(), asyncio.StreamWriter
            proc = Mock(stdout=reader, stdin=Mock(spec=writer))
            proc.stdin.write.side_effect = lambda data: self.sent.append(json.loads(data))
            banner = {"serverInfo": {"name": "ego-browser"}}
            for seq, payload in enumerate([banner, "space_id=sp_123", result + "\n" + body], 1):
                if seq > 1:
                    payload = {"content": [{"text": payload}]}
                reader.feed_data(json.dumps({"id": seq, "result": payload}).encode() + b"\n")
            reader.feed_eof()
            return await ego._run(proc, "console.log(await p.snapshot());")

        with (
            patch.object(ego, "status", side_effect=states),
            patch.object(ego.secrets, "token_hex", return_value="mock"),
        ):
            return asyncio.run(mock_stdio())

    def test_require_positive_completion(self):
        with self.assertRaises(ego.SetupRequired):
            self.exchange(
                ["ready", "ready"], body="--- stdout ---\nPlease complete the onboarding process first."
            )
        with self.assertRaisesRegex(RuntimeError, "completion"):
            self.exchange(["ready", "ready"], body="OK")
        with (
            patch.object(ego, "status", return_value="ready"),
            patch.object(ego, "_serve", side_effect=ego.SetupRequired()),
            patch.object(sys, "stdin", io.StringIO("example")),
            patch.object(sys, "stderr", io.StringIO()),
        ):
            self.assertEqual(ego.main(), 2)
            self.assertTrue(ego.SETUP.is_file())
            self.assertEqual(ego.SETUP.stat().st_size, 0)

    def test_mcp_flow(self):
        self.assertEqual(self.exchange(["ready", "ready"]), "OK")
        self.assertEqual(
            [q["method"] for q in self.sent],
            ["initialize", "notifications/initialized", "tools/call", "tools/call"],
        )
        self.assertEqual(self.sent[2]["params"]["name"], "space_open")
        self.assertEqual(self.sent[3]["params"]["name"], "code_run")
        args = self.sent[3]["params"]["arguments"]
        self.assertEqual(args["space_id"], "sp_123")
        self.assertIn("createTaskSpace(", args["code"])
        self.assertIn('task.page("p1")', args["code"])
        self.assertIn("finally { await task.finish({keep:[]})", args["code"])
        self.assertLess(
            args["code"].index("quiet-started-mock"), args["code"].index("createTaskSpace(")
        )
        self.assertGreater(
            args["code"].index("quiet-finished-mock"), args["code"].index("task.finish(")
        )

    def test_setup_cannot_be_triggered_by_page_or_partial_run(self):
        msg = "Please complete the onboarding process first."
        for result in ["status=failed exit_code=1", "status=running"]:
            with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
                self.exchange(["ready", "ready"], result, msg)
        for output in [
            "text " + msg,
            "quiet-started-mock\n" + msg,
            "quiet-finished-mock\nquiet-started-mock",
        ]:
            with self.assertRaisesRegex(RuntimeError, "completion"):
                self.exchange(["ready", "ready"], body=output)
        body = "quiet-started-mock\n" + msg + "\nquiet-finished-mock"
        self.assertEqual(self.exchange(["ready", "ready"], body=body), msg)
        self.assertFalse(ego.SETUP.exists())
        with self.assertRaises(ego.SetupRequired):
            self.exchange(
                ["ready", "ready"],
                body="--- stdout ---\n" + msg + " A setup window has opened; finish first.",
            )

    def test_no_restart_or_retry(self):
        with self.assertRaises(RuntimeError):
            self.exchange(["ready", "closed"])
        self.assertEqual(len(self.sent), 3)
        for result in ("status=failed exit_code=1", "status=running\nstatus=completed exit_code=0"):
            with self.assertRaises(RuntimeError):
                self.exchange(["ready", "ready"], result)
            self.assertEqual(len(self.sent), 4)


if __name__ == "__main__":
    unittest.main()
