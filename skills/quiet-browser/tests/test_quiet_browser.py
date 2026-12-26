"""Checks run offline. The macOS integration probe never launches a browser."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ego_mcp
import quiet_browser as qb


class GuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = self.root / "run"
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(
            patch.multiple(
                qb,
                RUN=self.run_dir,
                HOME=self.root,
                PROFILES=self.root / "profiles",
                BINARY=sys.executable,
            )
        )
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.gate = stack.enter_context(patch.object(qb, "gate", return_value=None))
        self.ego = stack.enter_context(patch.object(ego_mcp, "status", return_value="missing"))
        self.shell = stack.enter_context(
            patch.object(qb, "engine", return_value=self.root / "chrome-headless-shell")
        )
        self.exec = stack.enter_context(patch.object(qb.subprocess, "run"))
        self.err = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def test_denied_before_io(self):
        self.gate.return_value = "macOS-service-denied"
        self.assertEqual(qb.new(["about:blank"]), 2)
        self.assertEqual(json.loads(self.err.getvalue())["next"], "authorized-hidden-tab")
        self.assertFalse(self.run_dir.exists())
        self.exec.assert_not_called()

    def test_optional_ego(self):
        for status in ["missing", "unknown", "closed", "ready"]:
            self.ego.return_value = status
            self.assertEqual(qb.route(None)["next"], "agent-browser")
            self.assertEqual(
                qb.route("headless-shell-missing")["next"],
                "ego-mcp" if status == "ready" else "authorized-hidden-tab",
            )

    def test_denied_never_starts_local_fallback(self):
        self.ego.return_value = "ready"
        for reason in ("macOS-service-denied", "restricted-execution", "sandbox-check-unavailable"):
            self.gate.return_value = reason
            self.assertEqual(qb.route(reason)["next"], "authorized-hidden-tab")
            with patch.object(ego_mcp, "main") as start, self.assertRaisesRegex(ValueError, reason):
                qb.main(["ego"])
            start.assert_not_called()

    def test_can_close_if_browser_cache_is_removed(self):
        self.shell.return_value = None
        self.exec.return_value.returncode = 0
        with patch.object(qb, "live", return_value=True):
            sn = "quiet-" + "a" * 16
            with self.assertRaisesRegex(ValueError, "headless-shell-missing"):
                qb.main([sn, "snapshot"])
            self.assertEqual(qb.main([sn, "close"]), 0)
        self.exec.assert_called_once()
        self.assertEqual(self.exec.call_args.args[0][-1], "close")
        self.assertEqual(self.exec.call_args.kwargs["env"]["AGENT_BROWSER_EXECUTABLE_PATH"], os.devnull)

    def test_no_desktop_or_foreign_session(self):
        self.shell.return_value = None
        self.assertEqual(qb.new(["about:blank"]), 2)
        self.shell.return_value = self.root / "chrome-headless-shell"
        for env in [
            "AGENT_BROWSER_AUTO_CONNECT",
            "AGENT_BROWSER_CONFIG",
            "AGENT_BROWSER_PROVIDER",
            "AGENT_BROWSER_ARGS",
            "AGENT_BROWSER_SESSION",
        ]:
            with patch.dict(os.environ, {env: "test"}):
                self.assertEqual(qb.new(["about:blank"]), 2)
        self.exec.assert_not_called()

    def test_snapshot_flags(self):
        for flag in ("-i", "-c", "-u", "-s", "-d", "--depth", "-50", "--urls", "@e4"):
            self.assertTrue(qb.action_argument(flag))

    def test_failure_not_replayed(self):
        self.exec.return_value.returncode = 1
        for _ in range(2):
            self.assertEqual(qb.new(["https://example.invalid"]), 2)
        self.exec.assert_called_once()
        args = self.exec.call_args.args[0]
        self.assertEqual(args[-2:], ["open", "about:blank"])
        self.assertIn("--no-auto-connect", args)
        self.assertEqual(args[args.index("--headed") + 1], "false")
        self.assertTrue(args[args.index("--executable-path") + 1].endswith("/chrome-headless-shell"))
        self.assertNotIn("--no-sandbox", args)
        self.assertEqual(qb.preflight(), "launch-cooldown")

    def test_no_ego_on_normal_open(self):
        self.exec.return_value.returncode = 0
        with patch.object(qb, "live", return_value=True):
            self.assertEqual(qb.new(["https://example.invalid"]), 0)
        self.assertEqual(self.exec.call_count, 2)
        self.ego.assert_not_called()
        self.assertRegex(self.out.getvalue().strip(), qb.ID)

    def test_account_keys_and_permissions(self):
        first = qb.shared_profile("https://EXAMPLE.org:443/private?q=secret", "main")
        self.assertEqual(first, qb.shared_profile("https://example.org/home#anchor", "main"))
        self.assertEqual(first.stat().st_mode & 0o777, 0o700)
        self.assertEqual(first.parent, qb.PROFILES.resolve())
        for part in ["main", "example", "private", "secret"]:
            self.assertNotIn(part, first.name)
        for url, alias in [
            ("https://example.org", "work"),
            ("https://other.example.org", "main"),
            ("http://example.org", "main"),
            ("https://example.org:444", "main"),
        ]:
            self.assertNotEqual(first, qb.shared_profile(url, alias))
        self.exec.assert_not_called()

    def test_no_untrusted_profile(self):
        for url, alias in [
            ("file:///tmp/a", "main"),
            ("https://example.org", "../foo"),
            ("https://example.org", "name@example.org"),
            ("https://user:pass@example.org/", "main"),
            ("https://", "main"),
            ("https://example.org:bad", "main"),
        ]:
            with self.assertRaises(ValueError):
                qb.new([url, "--account", alias])
        self.assertFalse(qb.PROFILES.exists())
        outside = self.root / "outside"
        outside.mkdir(mode=0o700)
        qb.PROFILES.symlink_to(outside)
        with self.assertRaises(ValueError):
            qb.shared_profile("https://example.org", "main")
        self.assertFalse(list(outside.iterdir()))
        self.exec.assert_not_called()

    def test_manual_profile_private_and_no_symlinks(self):
        outside = self.root / "outside"
        (outside / "p").mkdir(mode=0o700, parents=True)
        qb.PROFILES.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "root"):
            qb.profile_path(str(qb.PROFILES / "p"))
        qb.PROFILES.unlink()
        qb.PROFILES.mkdir(mode=0o700)
        p = qb.PROFILES / "p"
        p.mkdir(mode=0o700)
        p.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "private"):
            qb.profile_path(str(p))
        p.chmod(0o700)
        (qb.PROFILES / "link").symlink_to(qb.PROFILES)
        for path in (qb.PROFILES / "link" / "p", p / ".." / "p"):
            with self.assertRaisesRegex(ValueError, "dedicated"):
                qb.profile_path(str(path))
        self.assertEqual(qb.profile_path(str(p)), p.resolve())
        self.exec.assert_not_called()

    def test_shared_account_rejects_lock_or_redirect(self):
        url = "https://example.org"
        p = qb.shared_profile(url, "main")
        (p / "SingletonLock").symlink_to("gone")
        with self.assertRaisesRegex(ValueError, "locked"):
            qb.new([url, "--account", "main"])
        (p / "SingletonLock").unlink()
        p.rmdir()
        p.symlink_to(self.root)
        with self.assertRaises(ValueError):
            qb.new([url, "--account", "main"])
        self.exec.assert_not_called()

    def test_stable_chrome_discovery_never_infers_login(self):
        self.exec.return_value.stdout = (
            b"/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary\n"
        )
        self.assertEqual(qb.stable_chrome(), "not-seen")
        self.exec.return_value.stdout = (
            b"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome\n"
        )
        self.assertEqual(qb.stable_chrome(), "running")
        self.exec.side_effect = PermissionError()
        self.assertEqual(qb.stable_chrome(), "unknown")

    def test_session_and_profile_guards(self):
        s = "quiet-" + "a" * 16
        self.run_dir.mkdir(mode=0o700)
        profile = qb.PROFILES / "dedicated"
        profile.mkdir(mode=0o700, parents=True)
        self.assertEqual(qb.profile_path(str(profile)), profile.resolve())
        with self.assertRaises(ValueError):
            qb.profile_path(str(self.root))
        with patch.object(qb, "live", return_value=True):
            qb.reserve_profile(s, profile)
            with self.assertRaisesRegex(ValueError, "profile locked"):
                qb.reserve_profile("quiet-" + "b" * 16, profile)
            for action in [
                ["close", "--all"],
                ["snapshot", "-p", "ios"],
                ["snapshot", "-p=safari"],
                ["snapshot", "--provider=remote"],
                ["open", "--auto-connect"],
                ["connect", "9222"],
                ["snapshot", "--session", "default"],
                ["open", "--args", "--no-sandbox"],
            ]:
                with self.assertRaises(ValueError):
                    qb.main([s] + action)
        with self.assertRaisesRegex(ValueError, "no relaunch"):
            qb.main([s, "snapshot"])
        self.exec.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin", "macOS Seatbelt")
class SandboxTest(unittest.TestCase):
    def test_services_are_probed_without_launch(self):
        for service in ["com.apple.coreservices.launchservicesd", "com.apple.windowserver.active"]:
            profile = f'(version 1)(allow default)(deny mach-lookup (global-name "{service}"))'
            cmd = [
                "/usr/bin/sandbox-exec",
                "-p",
                profile,
                sys.executable,
                "-B",
                str(Path(qb.__file__).resolve()),
                "doctor",
            ]
            result = json.loads(subprocess.check_output(cmd, text=True, timeout=10))
            self.assertEqual(result["reason"], "macOS-service-denied")
            self.assertNotEqual(result["next"], "agent-browser")


if __name__ == "__main__":
    unittest.main()
