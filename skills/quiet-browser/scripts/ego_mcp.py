"""On-demand Ego MCP. Stdin is trusted agent-authored code, never website data."""

import asyncio
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

CLI = Path.home() / ".local/bin/ego-browser"
SETUP = Path.home() / ".local/share/quiet-browser/ego-needs-setup"


class SetupRequired(RuntimeError):
    pass


def pause_setup():
    SETUP.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        SETUP.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass


def status():
    """Match the installed app's main executable, not helpers or a stale link."""
    try:
        if not os.access(CLI, os.X_OK):
            return "missing"
        binary = CLI.resolve(strict=True)
        if not os.access(binary.with_name("ego-browser-mcp"), os.X_OK):
            return "missing"
        app = next(p for p in binary.parents if p.name == "ego lite.app")
        executable = app / "Contents/MacOS/ego lite"
        if not executable.is_file():
            return "missing"
        names = subprocess.run(
            ["/bin/ps", "-U", str(os.getuid()), "-o", "comm="],
            capture_output=True,
            timeout=2,
            check=True,
        ).stdout.splitlines()
        if os.fsencode(executable) not in names:
            return "closed"
        return "setup-required" if SETUP.exists() else "ready"
    except (OSError, RuntimeError, StopIteration, subprocess.SubprocessError):
        return "unknown"


async def _run(proc, script):
    async def rpc(method, params, seq=None):
        req = {"jsonrpc": "2.0", "method": method, "params": params}
        if seq is not None:
            req["id"] = seq
        proc.stdin.write(json.dumps(req).encode() + b"\n")
        await proc.stdin.drain()
        while seq is not None:
            msg = json.loads(await proc.stdout.readline())
            if msg.get("id") == seq:
                if "error" in msg:
                    raise RuntimeError("MCP error")
                return msg["result"]

    async def call(name, args, seq):
        if status() != "ready":
            raise RuntimeError("Ego closed")
        result = await rpc("tools/call", {"name": name, "arguments": args}, seq)
        if result.get("isError"):
            raise RuntimeError("MCP tool failed")
        return result["content"][0]["text"]

    hello = await rpc(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "quiet-browser", "version": "1"},
        },
        1,
    )
    if hello["serverInfo"]["name"] != "ego-browser":
        raise RuntimeError("unexpected MCP")
    await rpc("notifications/initialized", {})
    opened = await call(
        "space_open", {"name": "quiet-" + secrets.token_hex(8), "include_skill": False}, 2
    )
    space = re.search(r"\bspace_id=(sp_[\w-]+)", opened.splitlines()[0])
    if not space:
        raise RuntimeError("space unavailable")
    # Ego can return exit_code=0 after opening onboarding without executing any JS.
    nonce = secrets.token_hex(12)
    started, done = "quiet-started-" + nonce, "quiet-finished-" + nonce
    code = (
        f"console.log({json.dumps(started)});\n"
        "const task = await createTaskSpace(EGO_CLOUD_TASK_SPACE_NAME);\n"
        'try { const p = task.page("p1");\n'
        + script
        + "\n} finally { await task.finish({keep:[]}); }"
        + "\nconsole.log("
        + json.dumps(done)
        + ");"
    )
    result = await call(
        "code_run", {"space_id": space[1], "code": code, "timeout_ms": 55000, "wait_ms": 60000}, 3
    )
    head, _, body = result.partition("\n")
    if not {"status=completed", "exit_code=0"} <= set(head.split()):
        raise RuntimeError("unconfirmed run")
    lines = body.splitlines()
    if started not in lines and re.fullmatch(
        r"Please complete the onboarding process first\.(?: A setup window has opened; [^\r\n]*)?",
        body.strip().removeprefix("--- stdout ---").strip(),
    ):
        raise SetupRequired()
    if started not in lines or done not in lines or lines.index(done) <= lines.index(started):
        raise RuntimeError("task completion not confirmed")
    return "\n".join(line for line in lines if line not in (started, done)).strip()


async def _serve(script):
    # A fresh local MCP process, without inheriting cloud routing or auth files.
    with tempfile.TemporaryDirectory(prefix="quiet-mcp-") as root:
        empty = root + "/absent.json"
        proc = await asyncio.create_subprocess_exec(
            str(CLI),
            "mcp",
            "serve",
            "--config-file",
            empty,
            "--auth-file",
            empty,
            "--daemon-config",
            empty,
            "--file-root",
            root,
            cwd=root,
            env={k: v for k, v in os.environ.items() if not k.startswith(("EGO_", "NODE_"))},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=1024 * 1024,
        )
        try:
            return await asyncio.wait_for(_run(proc, script), 75)
        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()


def main():
    state = status()
    if state != "ready":
        print(f"Ego MCP: {state}，跳过。", file=sys.stderr)
        return 2
    script = "" if sys.stdin.isatty() else sys.stdin.read().strip()
    if not script:
        print("请从 stdin 提供可信 JS 片段，p 是新任务页。", file=sys.stderr)
        return 2
    try:
        print(asyncio.run(_serve(script)))
        return 0
    except SetupRequired:
        pause_setup()
        print("Ego 需要完成应用初始化，已暂停兜底。", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError, LookupError, TypeError, asyncio.TimeoutError):
        print("Ego 任务或清理结果未确认，请先核对状态，不要重复提交。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
