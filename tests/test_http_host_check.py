"""The HTTP transport on a loopback address answers only requests addressed to it.

FastMCP (4.2.9 and later) applies this check when the server is started with `run`; the
README and the wiki tell a user behind a reverse proxy or tunnel which two settings name the
public host. These tests start the real command on a free local port, without credentials
(a client's first request, `initialize`, needs none), and keep that text true.
"""

import contextlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_HOST = "mcp.example.com"
PUBLIC_ORIGIN = "https://client.example"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "host-check", "version": "0"},
    },
}
START = (
    "import sys; from capital_mcp.cli import main; "
    "sys.argv = ['capitalcom-mcp', 'run', '--transport', 'http', "
    "'--host', sys.argv[1], '--port', sys.argv[2]]; main()"
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def _server(tmp_path: Path, host: str = "127.0.0.1", **settings: str):
    """The server on `host` and a free port; yields the port and the path of its log."""
    port = _free_port()
    home = tmp_path / "home"
    cwd = tmp_path / "cwd"  # an empty folder: no .env for the server or FastMCP to pick up
    home.mkdir()
    cwd.mkdir()
    log = tmp_path / "server.log"
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(ROOT),
        "FASTMCP_CHECK_FOR_UPDATES": "off",  # no request to PyPI at start
        **settings,
    }
    with log.open("w") as out:
        process = subprocess.Popen(
            [sys.executable, "-c", START, host, str(port)],
            cwd=cwd,
            env=env,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 30
            while True:
                if process.poll() is not None:
                    raise AssertionError(f"the server stopped at start:\n{log.read_text()}")
                with contextlib.suppress(OSError), socket.create_connection(
                    ("127.0.0.1", port), timeout=0.2
                ):
                    break
                if time.monotonic() > deadline:
                    raise AssertionError(f"the server did not start:\n{log.read_text()}")
                time.sleep(0.1)
            yield port, log
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _initialize(port: int, **headers: str) -> httpx.Response:
    return httpx.post(
        f"http://127.0.0.1:{port}/mcp",
        json=INITIALIZE,
        headers={"Accept": "application/json, text/event-stream", **headers},
        timeout=10,
    )


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_a_loopback_server_refuses_another_host_and_another_origin(tmp_path, host):
    with _server(tmp_path, host) as (port, log):
        assert _initialize(port).status_code == 200
        refused_host = _initialize(port, Host=PUBLIC_HOST)
        refused_origin = _initialize(port, Origin=PUBLIC_ORIGIN)
        _initialize(port, Host="second.example.com")
        logged = " ".join(log.read_text().split())
    assert (refused_host.status_code, refused_host.text) == (421, "Misdirected Request")
    assert (refused_origin.status_code, refused_origin.text) == (403, "Forbidden Origin")
    # What the troubleshooting page says about the log.
    assert PUBLIC_HOST in logged and "FASTMCP_HTTP_ALLOWED_HOSTS" in logged
    assert "second.example.com" not in logged
    assert PUBLIC_ORIGIN not in logged


def test_the_allowed_host_setting_lets_the_public_host_in_but_not_an_origin(tmp_path):
    with _server(tmp_path, FASTMCP_HTTP_ALLOWED_HOSTS=json.dumps([PUBLIC_HOST])) as (port, _):
        assert _initialize(port, Host=PUBLIC_HOST).status_code == 200
        assert _initialize(port, Host="other.example.com").status_code == 421
        assert _initialize(port, Host=PUBLIC_HOST, Origin=PUBLIC_ORIGIN).status_code == 403


def test_both_settings_let_the_public_host_and_its_client_origin_in(tmp_path):
    settings = {
        "FASTMCP_HTTP_ALLOWED_HOSTS": json.dumps([PUBLIC_HOST]),
        "FASTMCP_HTTP_ALLOWED_ORIGINS": json.dumps([PUBLIC_ORIGIN]),
    }
    with _server(tmp_path, **settings) as (port, _):
        assert _initialize(port, Host=PUBLIC_HOST, Origin=PUBLIC_ORIGIN).status_code == 200
        assert _initialize(port, Origin="https://other.example").status_code == 403


@pytest.mark.parametrize(
    "settings",
    [
        {"FASTMCP_HTTP_ALLOWED_HOSTS": json.dumps([f"https://{PUBLIC_HOST}"])},
        {"CAP_ENV_FILE": "{tmp}/cap.env"},
    ],
    ids=["a host written with its scheme", "the setting only in the CAP_ENV_FILE file"],
)
def test_what_the_docs_say_does_not_let_the_public_host_in(tmp_path, settings):
    (tmp_path / "cap.env").write_text(f"FASTMCP_HTTP_ALLOWED_HOSTS={json.dumps([PUBLIC_HOST])}\n")
    settings = {name: value.replace("{tmp}", str(tmp_path)) for name, value in settings.items()}
    with _server(tmp_path, **settings) as (port, _):
        assert _initialize(port, Host=PUBLIC_HOST).status_code == 421


def test_a_setting_that_is_no_json_list_stops_the_server_at_start(tmp_path):
    with pytest.raises(AssertionError, match="Input should be a valid list"), _server(
        tmp_path, FASTMCP_HTTP_ALLOWED_HOSTS=PUBLIC_HOST
    ):
        pass
