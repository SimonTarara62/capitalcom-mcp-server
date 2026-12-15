import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
# Run as ``python3 scripts/introspect_stdio.py`` the script's directory is on sys.path.
sys.path.insert(0, str(_SCRIPTS))
_spec = importlib.util.spec_from_file_location("introspect_stdio", _SCRIPTS / "introspect_stdio.py")
introspect = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(introspect)

# A fake stdio server. argv: TOOLS DELAY MODE
#   MODE "polite":  answers tools/list, exits cleanly at end of input.
#   MODE "greedy":  like the real server, exits at end of input WITHOUT answering a pending request.
#   MODE "silent":  writes a line to stderr and exits before answering anything.
_FAKE = r"""
import json, sys, threading, time

tools, delay, mode = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
if mode == "silent":
    print("fake server: cannot start", file=sys.stderr, flush=True)
    sys.exit(3)

def say(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()

def answer_tools(msg_id):
    time.sleep(delay)
    say({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": [{"name": f"t{i}"} for i in range(tools)]}})

for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if method == "initialize":
        say({"jsonrpc": "2.0", "id": message["id"],
             "result": {"serverInfo": {"name": "fake", "version": "9.9.9"}}})
    elif method == "tools/list":
        thread = threading.Thread(target=answer_tools, args=(message["id"],), daemon=True)
        thread.start()
        if mode == "polite":
            thread.join()
# end of input
if mode == "greedy":
    import os
    os._exit(0)
"""


def _server(tmp_path: Path, tools: int, delay: float = 0.0, mode: str = "polite") -> list[str]:
    path = tmp_path / "fake_server.py"
    path.write_text(_FAKE, encoding="utf-8")
    return [sys.executable, str(path), str(tools), str(delay), mode]


@pytest.fixture(autouse=True)
def _short_waits(monkeypatch):
    monkeypatch.setattr(introspect, "FIRST_REPLY_SECONDS", 5.0)
    monkeypatch.setattr(introspect.smoke_bundle, "READ_SECONDS", 5.0)
    monkeypatch.setattr(introspect.smoke_bundle, "EXIT_SECONDS", 5.0)


def test_passes_when_the_server_answers(tmp_path, capsys):
    code = introspect.main(["--min-tools", "40", "--", *_server(tmp_path, 42)])
    assert code == 0
    assert capsys.readouterr().out.strip() == "introspect: version 9.9.9, 42 tools, clean exit"


def test_waits_for_an_answer_that_end_of_input_would_lose(tmp_path, capsys):
    # The real server drops a pending answer when its input ends. A client that closes the
    # input right after its last request (a shell pipe) loses the answer; this one must not.
    code = introspect.main(["--min-tools", "40", "--", *_server(tmp_path, 42, 0.5, "greedy")])
    assert code == 0
    assert "42 tools, clean exit" in capsys.readouterr().out


def test_fails_below_the_minimum(tmp_path, capsys):
    code = introspect.main(["--min-tools", "40", "--", *_server(tmp_path, 3)])
    captured = capsys.readouterr()
    assert code == 1
    assert "introspect: FAILED:" in captured.err
    assert "3 tools" in captured.err and "40" in captured.err


def test_fails_when_the_server_exits_without_answering(tmp_path, capsys):
    code = introspect.main(["--min-tools", "40", "--", *_server(tmp_path, 42, mode="silent")])
    captured = capsys.readouterr()
    assert code == 1
    assert "introspect: FAILED:" in captured.err
    assert "fake server: cannot start" in captured.err


def test_usage_error_without_a_command(capsys):
    assert introspect.main(["--min-tools", "40"]) == 2
    assert introspect.main(["--min-tools", "40", "--"]) == 2
    capsys.readouterr()
