import importlib.util
import os
import sys
import time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "smoke_bundle", Path(__file__).resolve().parents[1] / "scripts" / "smoke_bundle.py"
)
smoke = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smoke)

_MANIFEST = {
    "version": "1.2.3",
    "server": {
        "mcp_config": {
            "command": "uv",
            "args": ["run", "--frozen", "--no-build", "--directory", "${__dirname}", "server.py"],
            "env": {"CAP_API_KEY": "${user_config.cap_api_key}"},
        }
    },
}

_LOCK = """
version = 1

[[package]]
name = "pyyaml"
version = "6.0.2"

[[package]]
name = "typing-extensions"
version = "4.12.2"
"""


def test_manifest_command_keeps_a_path_with_spaces_as_one_argument():
    cmd = smoke.manifest_command(_MANIFEST, Path("/x/bundle dir"))
    assert cmd == [
        "uv", "run", "--frozen", "--no-build", "--directory", "/x/bundle dir", "server.py",
    ]


def test_manifest_command_uses_the_manifest_not_a_copy():
    manifest = {
        "server": {"mcp_config": {"command": "other", "args": ["go", "${__dirname}/sub", "x"]}}
    }
    assert smoke.manifest_command(manifest, Path("/b")) == ["other", "go", "/b/sub", "x"]


def test_not_in_lock_normalises_names():
    installed = [
        {"name": "PyYAML", "version": "6.0.2"},
        {"name": "typing_extensions", "version": "4.12.2"},
    ]
    assert smoke.not_in_lock(installed, _LOCK) == []


def test_not_in_lock_reports_a_foreign_version():
    installed = [
        {"name": "PyYAML", "version": "6.0.1"},
        {"name": "extra.pkg", "version": "1.0"},
    ]
    assert smoke.not_in_lock(installed, _LOCK) == ["PyYAML==6.0.1", "extra.pkg==1.0"]


@pytest.mark.skipif(sys.platform == "win32", reason="the Windows branch runs in CI")
def test_kill_stops_the_whole_process_tree(tmp_path):
    parent = (
        "import subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print(c.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    server = smoke._Server([sys.executable, "-c", parent], dict(os.environ), tmp_path / "err.txt")
    child_pid = int(server._lines.get(timeout=10))
    parent_pid = server.proc.pid
    server.kill()

    def alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    deadline = time.monotonic() + 5
    while alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not alive(child_pid)
    assert not alive(parent_pid)


@pytest.mark.skipif(sys.platform == "win32", reason="the Windows branch runs in CI")
def test_kill_after_the_server_already_exited_does_not_raise(tmp_path):
    server = smoke._Server([sys.executable, "-c", "pass"], dict(os.environ), tmp_path / "err.txt")
    time.sleep(1)  # let it die; it is not reaped until kill() waits for it
    server.kill()
    assert server.proc.returncode is not None
