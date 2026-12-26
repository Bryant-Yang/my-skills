"""Run a trusted local Python file defining synchronous run(page). Never evaluate page-supplied code."""

import inspect
import json
import os
import platform
import runpy
import sys
from contextlib import closing
from pathlib import Path

import quiet_browser


def headless_shell(manifest):
    # Match this Python driver's revision, even if other projects have newer caches.
    browsers = json.loads(manifest.read_text())["browsers"]
    revision = next(b["revision"] for b in browsers if b["name"] == "chromium-headless-shell")
    if not str(revision).isdecimal():
        raise ValueError("invalid headless shell revision")
    arch = {"arm64": "arm64", "x86_64": "x64"}[platform.machine()]
    root = (Path.home() / "Library/Caches/ms-playwright").resolve()
    build = root / f"chromium_headless_shell-{revision}"
    shell = build / f"chrome-headless-shell-mac-{arch}/chrome-headless-shell"
    if (
        not (build / "INSTALLATION_COMPLETE").is_file()
        or shell.resolve() != shell
        or not shell.is_file()
        or not os.access(shell, os.X_OK)
    ):
        raise FileNotFoundError("headless shell unavailable")
    return shell


def driver():
    import playwright
    from playwright.sync_api import sync_playwright

    manifest = Path(playwright.__file__).parent / "driver/package/browsers.json"
    return sync_playwright, headless_shell(manifest)


def execute(start, shell, run):
    # A fresh context and a small browser environment keep login state out of the run.
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    with start() as pw:
        browser = pw.chromium.launch(
            executable_path=str(shell),
            headless=True,
            chromium_sandbox=True,
            args=["--mute-audio"],
            env=env,
        )
        with closing(browser), closing(browser.new_context(accept_downloads=False)) as context:
            result = run(context.new_page())
            if inspect.isgenerator(result) or inspect.iscoroutine(result):
                result.close()
            if inspect.isawaitable(result) or inspect.isgenerator(result) or inspect.isasyncgen(result):
                raise TypeError("run(page) must complete its work synchronously")


def main(args):
    if len(args) != 1 or Path(args[0]).suffix != ".py" or not Path(args[0]).is_file():
        print("用法: quiet-browser playwright TASK.py", file=sys.stderr)
        return 2
    reason = quiet_browser.gate()
    if reason or any(
        k.startswith(("PLAYWRIGHT_", "PW_", "PWDEBUG", "NODE_OPTIONS", "NODE_PATH")) for k in os.environ
    ):
        print("quiet-browser:", reason or "playwright-env-conflict", file=sys.stderr)
        return 2
    try:
        start, shell = driver()
    except (ImportError, OSError, KeyError, StopIteration, ValueError, RuntimeError, TypeError):
        print("本机 Playwright 或配套 Headless Shell 不可用，已停止。", file=sys.stderr)
        return 2
    run = runpy.run_path(args[0]).get("run")
    if (
        not inspect.isfunction(run)
        or inspect.iscoroutinefunction(run)
        or inspect.isgeneratorfunction(run)
        or inspect.isasyncgenfunction(run)
    ):
        print("TASK.py 需要定义同步函数 run(page)。", file=sys.stderr)
        return 2
    inspect.signature(run).bind(None)
    execute(start, shell, run)
    return 0


def report_error(kind, _exception, _traceback):
    # Playwright error text can include URLs, page content and private form values.
    print(f"Playwright 任务失败（{kind.__name__}），请核实后再操作。", file=sys.stderr)


if __name__ == "__main__":
    sys.excepthook = report_error
    sys.exit(main(sys.argv[1:]))
