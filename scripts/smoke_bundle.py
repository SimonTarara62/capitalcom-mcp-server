"""Start an unpacked bundle the way a client does and check that it answers.

Usage: python3 scripts/smoke_bundle.py BUNDLE_DIR [--tools N]

Standard library only, no shell: it runs on Linux, macOS and Windows.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

PREFIXES = ("CAP_", "CAPCTL_", "CAPITALCOM_MCP_")
FIRST_START_SECONDS = 60.0
READ_SECONDS = 30.0
EXIT_SECONDS = 20.0


class SmokeError(Exception):
    pass


def manifest_command(manifest: dict[str, Any], bundle_dir: Path) -> list[str]:
    """The manifest's own start command, with ``${__dirname}`` replaced by the bundle directory."""
    config = manifest["server"]["mcp_config"]
    args = [str(a).replace("${__dirname}", str(bundle_dir)) for a in config.get("args", [])]
    return [config["command"], *args]


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def not_in_lock(installed: list[dict[str, str]], lock_text: str) -> list[str]:
    """Installed ``name==version`` entries that the lock file does not list."""
    import tomllib  # here, not at the top: introspect_stdio.py imports this module on Python 3.10

    locked = {
        (_normalise(p["name"]), p["version"])
        for p in tomllib.loads(lock_text).get("package", [])
        if "version" in p
    }
    return [
        f"{p['name']}=={p['version']}"
        for p in installed
        if (_normalise(p["name"]), p["version"]) not in locked
    ]


def _child_env(home: Path, uv_cache: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(PREFIXES)}
    env["HOME"] = env["USERPROFILE"] = str(home)
    env["UV_CACHE_DIR"] = uv_cache
    return env


class _Server:
    """A child process speaking newline-delimited JSON-RPC, with deadlines on every read."""

    def __init__(self, cmd: list[str], env: dict[str, str], stderr_path: Path) -> None:
        self._stderr = stderr_path.open("wb")
        # Own process group, so the whole tree (uv and the server it spawns) can be stopped.
        group: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined,unused-ignore]
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        self.proc = subprocess.Popen(  # noqa: SIM115
            cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._stderr,
            **group,
        )
        self._lines: queue.Queue[bytes] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        if self.proc.stdout is None:
            raise SmokeError("server stdout is not piped")
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put(b"")

    def send(self, message: dict[str, Any]) -> None:
        if self.proc.stdin is None:
            raise SmokeError("server stdin is not piped")
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def reply(self, msg_id: int, seconds: float) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        while True:
            try:
                line = self._lines.get(timeout=max(deadline - time.monotonic(), 0.01))
            except queue.Empty:
                raise SmokeError(f"no reply to message {msg_id} within {seconds:.0f}s") from None
            if not line:
                raise SmokeError(f"server closed stdout before replying to message {msg_id}")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == msg_id:
                return message

    def close(self) -> int:
        if self.proc.stdin is None:
            raise SmokeError("server stdin is not piped")
        self.proc.stdin.close()
        try:
            return self.proc.wait(timeout=EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            raise SmokeError(f"server still running {EXIT_SECONDS:.0f}s after stdin closed") from None

    def kill(self) -> None:
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                    capture_output=True, check=False,
                )
            else:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            self.proc.wait(timeout=EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass  # never let a stuck kill replace the original failure
        finally:
            self._stderr.close()


def handshake(
    cmd: list[str], env: dict[str, str], first_wait: float, stderr_path: Path
) -> tuple[str, int]:
    server = _Server(cmd, env, stderr_path)
    try:
        server.send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke-bundle", "version": "0"},
                },
            }
        )
        init = server.reply(1, first_wait)
        if "result" not in init:
            raise SmokeError(f"initialize failed: {init}")
        version = init["result"]["serverInfo"]["version"]
        server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        server.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listed = server.reply(2, READ_SECONDS)
        if "result" not in listed:
            raise SmokeError(f"tools/list failed: {listed}")
        tools = len(listed["result"]["tools"])
        code = server.close()
        if code != 0:
            raise SmokeError(f"server exited with code {code} after stdin closed")
        return version, tools
    finally:
        server.kill()


def _check_start(
    label: str,
    cmd: list[str],
    env: dict[str, str],
    first_wait: float,
    stderr_path: Path,
    version: str,
    min_tools: int | None,
    tools: int | None,
) -> None:
    got_version, got_tools = handshake(cmd, env, first_wait, stderr_path)
    if got_version != version:
        raise SmokeError(f"{label}: server version {got_version}, manifest says {version}")
    if tools is not None and got_tools != tools:
        raise SmokeError(f"{label}: {got_tools} tools, expected {tools}")
    if min_tools is not None and got_tools < min_tools:
        raise SmokeError(f"{label}: {got_tools} tools, expected at least {min_tools}")
    print(f"smoke: {label}: version {got_version}, {got_tools} tools, clean exit")


def _run(bundle_dir: Path, tools: int | None, work: Path) -> None:
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]
    cmd = manifest_command(manifest, bundle_dir)
    cache = subprocess.run(
        ["uv", "cache", "dir"], capture_output=True, text=True, check=True
    ).stdout.strip()
    home = work / "home"
    home.mkdir()
    env = _child_env(home, cache)
    stderr_path = work / "stderr.txt"
    min_tools = None if tools is not None else 40

    _check_start("first start", cmd, env, FIRST_START_SECONDS, stderr_path, version, min_tools, tools)

    listing = subprocess.run(
        ["uv", "pip", "list", "--format", "json"],
        cwd=bundle_dir, env=env, capture_output=True, text=True, check=True,
    ).stdout
    lock_text = (bundle_dir / "uv.lock").read_text(encoding="utf-8")
    foreign = not_in_lock(json.loads(listing), lock_text)
    if foreign:
        raise SmokeError(f"installed packages not in uv.lock: {', '.join(foreign)}")
    print("smoke: every installed package is in uv.lock")

    _check_start(
        "offline start", cmd, {**env, "UV_OFFLINE": "1"}, READ_SECONDS, stderr_path,
        version, min_tools, tools,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle_dir", type=Path)
    parser.add_argument("--tools", type=int, default=None, help="exact tool count (default: at least 40)")
    args = parser.parse_args(argv)
    bundle_dir = args.bundle_dir.resolve()
    with tempfile.TemporaryDirectory(prefix="smoke-bundle-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        try:
            _run(bundle_dir, args.tools, work)
        except (SmokeError, subprocess.CalledProcessError, OSError, KeyError, ValueError) as exc:
            print(f"smoke: FAILED: {exc}", file=sys.stderr)
            stderr_path = work / "stderr.txt"
            if stderr_path.exists():
                tail = stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
                print("smoke: last lines of the server's stderr:", file=sys.stderr)
                print("\n".join(tail), file=sys.stderr)
            return 1
    print("smoke: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
