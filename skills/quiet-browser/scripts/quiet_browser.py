#!/usr/bin/python3 -B
"""Keep agent-browser on a private socket and a windowless engine."""

import ctypes
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
HOME = Path.home()
RUN = HOME / "Library/Caches/quiet-browser"
PROFILES = HOME / ".local/share/quiet-browser/profiles"
BINARY = shutil.which("agent-browser") or "/opt/homebrew/bin/agent-browser"
PW_PYTHON = "/opt/homebrew/bin/python3.14"
ID = re.compile(r"quiet-[0-9a-f]{16}")
ACTIONS = {
    "open",
    "back",
    "forward",
    "reload",
    "snapshot",
    "get",
    "click",
    "dblclick",
    "hover",
    "fill",
    "type",
    "paste",
    "press",
    "key",
    "keydown",
    "keyup",
    "select",
    "check",
    "uncheck",
    "scroll",
    "scrollintoview",
    "focus",
    "wait",
    "is",
    "find",
    "count",
    "screenshot",
    "pdf",
    "eval",
    "drag",
    "upload",
    "download",
    "mouse",
    "keyboard",
    "tab",
    "frame",
    "dialog",
    "console",
    "errors",
    "set",
}
# Only action switches. Browser launch, attachment and cross-session options
# never come from the page or from a follow-up command.
OPTIONS = {
    "interactive",
    "urls",
    "compact",
    "depth",
    "selector",
    "annotate",
    "full",
    "json",
    "text",
    "exact",
    "name",
    "timeout",
    "visible",
    "load",
    "url",
    "fn",
    "label",
    "all",
    "raw",
    "new-tab",
    "native",
    "strategy",
    "format",
    "quality",
}


def gate():
    if sys.platform != "darwin":
        return "unsupported-platform"
    try:
        lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
        check = lib.sandbox_check
        # Darwin arm64: describe the fixed parameters before the vararg.
        check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        flags = 2 | ctypes.c_uint.in_dll(lib, "SANDBOX_CHECK_NO_REPORT").value
        for name in (b"com.apple.coreservices.launchservicesd", b"com.apple.windowserver.active"):
            if check(os.getpid(), b"mach-lookup", flags, ctypes.c_char_p(name)) != 0:
                return "macOS-service-denied"
        if check(os.getpid(), None, 0) != 0 or os.getenv("CODEX_SANDBOX") == "seatbelt":
            return "restricted-execution"
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return "sandbox-check-unavailable"
    return None


def engine():
    # Never let the CLI discover a desktop Chrome executable on this Mac.
    root = HOME / "Library/Caches/ms-playwright"
    found = root.glob("chromium_headless_shell-*/chrome-headless-shell-mac-*/chrome-headless-shell")

    def build(p):
        n = p.parents[1].name.rsplit("-", 1)[-1]
        return int(n) if n.isdigit() else -1

    for p in sorted(found, key=build, reverse=True):
        if p.is_file() and not p.is_symlink() and os.access(p, os.X_OK):
            return p
    return None


def preflight():
    reason = gate()
    if reason:
        return reason
    if not os.path.isfile(BINARY) or not os.access(BINARY, os.X_OK):
        return "agent-browser-missing"
    if not engine():
        return "headless-shell-missing"
    if any(k.startswith("AGENT_BROWSER_") and v for k, v in os.environ.items()):
        return "agent-browser-env-conflict"
    if (HOME / ".agent-browser/config.json").exists():
        return "check-user-config"
    if (Path.cwd() / "agent-browser.json").exists():
        return "check-project-config"
    try:
        if time.time() - (RUN / "launch-failed").stat().st_mtime < 300:
            return "launch-cooldown"
    except FileNotFoundError:
        pass
    return None


def route(reason):
    import ego_mcp

    ego = ego_mcp.status()
    fallback = "ego-mcp" if ego == "ready" else "authorized-hidden-tab"
    if reason in ("agent-browser-env-conflict", "check-user-config", "check-project-config"):
        fallback = "check-config"
    elif reason in (
        "macOS-service-denied",
        "restricted-execution",
        "sandbox-check-unavailable",
        "unsupported-platform",
    ):
        # A blocked local process must never trigger an alternate local launcher.
        fallback = "authorized-hidden-tab"
    return {"next": fallback if reason else "agent-browser", "reason": reason, "ego": ego}


def stable_chrome():
    """A running browser is necessary, but says nothing about extension access or site login."""
    try:
        names = subprocess.run(
            ["/bin/ps", "-U", str(os.getuid()), "-o", "comm="],
            capture_output=True,
            timeout=2,
            check=True,
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return (
        "running"
        if b"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" in names
        else "not-seen"
    )


def browser(sn, args, starting=False, profile=None):
    exe = engine()
    if not exe and args != ["close"]:
        raise ValueError("headless-shell-missing")
    env = dict(
        os.environ,
        AGENT_BROWSER_SOCKET_DIR=str(RUN),
        # If the cache changed during a live session, allow closing it only.
        AGENT_BROWSER_EXECUTABLE_PATH=str(exe or os.devnull),
        AGENT_BROWSER_IDLE_TIMEOUT_MS="900000",
        AGENT_BROWSER_HEADED="false",
        AGENT_BROWSER_AUTO_CONNECT="false",
        AGENT_BROWSER_ARGS="--mute-audio",
    )
    cmd = [BINARY, "--config", str(HERE / "isolated.json"), "--session", sn]
    if starting:
        cmd.extend(
            ["--no-auto-connect", "--headed", "false", "--executable-path", str(exe or os.devnull)]
        )
        if profile:
            cmd.extend(["--profile", str(profile)])
    return subprocess.run(
        cmd + args,
        env=env,
        check=False,
        stdout=subprocess.DEVNULL if starting else None,
        timeout=40 if starting else None,
    ).returncode


def live(sn):
    try:
        pid = int((RUN / (sn + ".pid")).read_text())
        if pid < 2 or not (RUN / (sn + ".sock")).is_socket():
            return False
        os.kill(pid, 0)
        return True
    except (ValueError, OSError):
        return False


def check_profile_root(create=False):
    if PROFILES.is_symlink() or PROFILES.resolve() != HOME.resolve() / PROFILES.relative_to(HOME):
        raise ValueError("unexpected profile root")
    if create:
        PROFILES.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        not PROFILES.is_dir()
        or PROFILES.stat().st_uid != os.getuid()
        or PROFILES.stat().st_mode & 0o022
    ):
        raise ValueError("unsafe profile root")


def shared_profile(url, alias):
    # The origin is an allocation key, not a boundary for SSO redirects.
    u = urlsplit(url)
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username is not None
        or "\\" in u.netloc
        or any(c.isspace() or ord(c) < 32 for c in url)
        or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", alias)
    ):
        raise ValueError("use an HTTP(S) site and a short non-secret lowercase account alias")
    port = u.port if u.port is not None else (443 if u.scheme == "https" else 80)
    # Avoid merging distinct sites through Python's legacy IDNA mappings.
    key = json.dumps([u.scheme, u.hostname, port, alias]).encode()
    path = PROFILES / ("site-" + hashlib.sha256(key).hexdigest()[:32])
    check_profile_root(create=True)
    path.mkdir(mode=0o700, exist_ok=True)
    return profile_path(str(path))


def profile_path(value):
    p = Path(value).expanduser()
    check_profile_root()
    if (
        not p.is_absolute()
        or not p.is_relative_to(PROFILES)
        or p == PROFILES
        or ".." in p.parts
        or p.resolve() != PROFILES.resolve() / p.relative_to(PROFILES)
    ):
        raise ValueError("dedicated profile path required")
    if not p.is_dir() or p.is_symlink() or p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077:
        raise ValueError("use a private owned profile directory (0700)")
    if os.path.lexists(p / "SingletonLock"):
        raise ValueError("profile locked; wait for owner")
    return p.resolve()


def reserve_profile(sn, path):
    # Headless Shell can omit Chromium's SingletonLock. Serialize claims
    # under launch.lock and keep only an inode, never a login or directory.
    st = path.stat()
    identity = f"{st.st_dev}:{st.st_ino}"
    for record in RUN.glob("quiet-*.profile"):
        if not ID.fullmatch(record.stem):
            continue
        if not live(record.stem):
            record.unlink(missing_ok=True)
        elif record.read_text() == identity:
            raise ValueError("profile locked; wait for owner")
    (RUN / (sn + ".profile")).write_text(identity)


def new(args):
    if len(args) not in (1, 3) or (len(args) == 3 and args[1] not in ("--profile", "--account")):
        raise ValueError("open URL [--account ALIAS | --profile ABSOLUTE_DEDICATED_PROFILE]")
    url = args[0]
    if url != "about:blank" and urlsplit(url).scheme not in ("http", "https", "file"):
        raise ValueError("expected http(s), file, or about:blank")
    # Seatbelt may also deny writes to the runtime directory. Probe first.
    reason = preflight()
    if reason:
        print(json.dumps(route(reason)), file=sys.stderr)
        return 2
    RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
    if RUN.is_symlink() or RUN.stat().st_uid != os.getuid() or RUN.stat().st_mode & 0o077:
        raise ValueError("private runtime directory required")
    with (RUN / "launch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        reason = preflight()
        if reason:
            print(json.dumps(route(reason)), file=sys.stderr)
            return 2
        profile = None
        if len(args) == 3:
            profile = shared_profile(url, args[2]) if args[1] == "--account" else profile_path(args[2])
        sn = "quiet-" + secrets.token_hex(8)
        if profile:
            reserve_profile(sn, profile)
        try:
            rc = browser(sn, ["open", "about:blank"], True, profile)
        except (OSError, subprocess.TimeoutExpired):
            rc = 1
        if rc or not live(sn):
            (RUN / "launch-failed").touch()
            if live(sn):
                browser(sn, ["close"], True)
            print(json.dumps(route("launch-failed")), file=sys.stderr)
            return 2
    print(sn, flush=True)
    if url != "about:blank":
        # A navigation failure is not permission to create a second session.
        if not live(sn):
            raise ValueError("session unavailable; no relaunch")
        return browser(sn, ["open", url], True, profile)
    return 0


def action_argument(arg):
    if arg.startswith("--"):
        return arg[2:].split("=", 1)[0] in OPTIONS
    if arg.startswith("-") and len(arg) > 1:
        # -p selects a provider; keep only snapshot switches or negative coordinates.
        return bool(re.fullmatch(r"-(?:[icuds]+|[0-9]+(?:[.][0-9]+)?)", arg))
    return True


def main(args):
    os.umask(0o077)
    if not args or args[0] in ("help", "--help", "-h"):
        print(
            "quiet-browser doctor | open URL [--account ALIAS | --profile PATH] | SESSION ACTION ... | SESSION close\n"
            "quiet-browser playwright TASK.py | ego < task.js | ego-resume (after manual setup)\n"
            "For existing Chrome sign-ins use your host's authorized background tab. "
            "--account is a separate persistent site profile, never a Chrome import."
        )
        return 0
    if args == ["doctor"]:
        report = route(preflight())
        shell = engine()
        report.update(
            headless_shell=shell.parents[1].name if shell else None,
            chrome_stable=stable_chrome(),
            chrome_auth="check-host-authorization-and-site-login",
            separate_profile="open URL --account ALIAS",
            playwright_python=os.access(PW_PYTHON, os.X_OK),
        )
        print(json.dumps(report))
        return 0
    if args[0] == "playwright":
        if len(args) != 2:
            raise ValueError("playwright TASK.py")
        if not os.access(PW_PYTHON, os.X_OK):
            raise ValueError("playwright-python-missing")
        os.execv(
            PW_PYTHON,
            [PW_PYTHON, "-B", str(HERE / "quiet_playwright.py"), str(Path(args[1]).absolute())],
        )
    if args == ["ego"]:
        import ego_mcp

        reason = gate()
        if reason:
            raise ValueError(reason)
        return ego_mcp.main()
    if args == ["ego-resume"]:
        import ego_mcp

        ego_mcp.SETUP.unlink(missing_ok=True)
        print("已解除 Ego 兜底暂停，实际可用性以下次任务为准。")
        return 0
    if args[0] == "open":
        return new(args[1:])
    if len(args) < 2 or not ID.fullmatch(args[0]):
        raise ValueError("expected an owned quiet-browser session")
    sn, action, *rest = args
    if args[1:] != ["close"] and (action not in ACTIONS or not all(action_argument(a) for a in rest)):
        raise ValueError("unsupported action or browser override")
    if not live(sn):
        raise ValueError("session unavailable; no relaunch")
    reason = gate()
    if reason or any(k.startswith("AGENT_BROWSER_") and v for k, v in os.environ.items()):
        raise ValueError(reason or "agent-browser-env-conflict")
    rc = browser(sn, args[1:])
    if action == "close" and not rc and not (RUN / (sn + ".sock")).exists():
        for ext in (".lock", ".target", ".profile"):
            (RUN / (sn + ext)).unlink(missing_ok=True)
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except subprocess.TimeoutExpired:
        sys.exit("quiet-browser: timed out; check the same session before any retry")
    except (OSError, ValueError) as err:
        sys.exit("quiet-browser: " + str(err))
