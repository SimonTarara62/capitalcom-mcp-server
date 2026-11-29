import json
import shlex
from datetime import datetime
from pathlib import Path

import pytest

from capital_mcp import client_setup as cs

NOW = datetime(2026, 11, 29, 12, 30, 45)
STAMP = "20261129-123045"


def _entry(client="cursor", **kw):
    return cs.server_entry(client, version="1.2.3", **kw)


@pytest.mark.parametrize("client", ["claude-desktop", "claude-code", "cursor"])
def test_entry_shape_pinned(client):
    assert _entry(client) == {
        "command": "uvx",
        "args": ["capitalcom-mcp==1.2.3", "run", "--transport", "stdio"],
    }


def test_entry_vscode_has_type():
    e = _entry("vscode")
    assert e["type"] == "stdio"
    assert e["command"] == "uvx"


def test_entry_unpinned_and_env_file():
    e = _entry("cursor", pin=False, env_file="/x/.env")
    assert e["args"][0] == "capitalcom-mcp"
    assert e["env"] == {"CAP_ENV_FILE": "/x/.env"}
    assert "env" not in _entry("cursor")


def test_unknown_client_rejected():
    with pytest.raises(cs.SetupError):
        _entry("emacs")


def test_config_document_top_keys():
    e = _entry()
    assert cs.config_document("cursor", e) == {"mcpServers": {"capitalcom": e}}
    assert cs.config_document("claude-desktop", e) == {"mcpServers": {"capitalcom": e}}
    assert cs.config_document("vscode", e) == {"servers": {"capitalcom": e}}


def _path(client, platform, env=None):
    return cs.default_config_path(
        client, platform=platform, home=Path("/h"), env=env or {}, cwd=Path("/w")
    )


def test_default_paths():
    assert _path("claude-desktop", "darwin") == Path(
        "/h/Library/Application Support/Claude/claude_desktop_config.json"
    )
    assert _path("claude-desktop", "linux") == Path("/h/.config/Claude/claude_desktop_config.json")
    assert _path("claude-desktop", "win32", {"APPDATA": "/a"}) == Path(
        "/a/Claude/claude_desktop_config.json"
    )
    assert _path("claude-desktop", "win32") == Path(
        "/h/AppData/Roaming/Claude/claude_desktop_config.json"
    )
    assert _path("cursor", "linux") == Path("/h/.cursor/mcp.json")
    assert _path("vscode", "darwin") == Path("/w/.vscode/mcp.json")
    assert _path("claude-code", "darwin") is None


def test_merge_creates_new_file(tmp_path):
    target = tmp_path / "a" / "b" / "mcp.json"
    assert cs.merge_into_file(target, "cursor", _entry(), force=False, now=NOW) is None
    text = target.read_text()
    assert text.endswith("\n")
    assert text == json.dumps({"mcpServers": {"capitalcom": _entry()}}, indent=2) + "\n"
    assert [p.name for p in target.parent.iterdir()] == ["mcp.json"]


def test_merge_preserves_and_backs_up(tmp_path):
    target = tmp_path / "c.json"
    original = json.dumps(
        {"theme": "dark", "mcpServers": {"other": {"command": "x"}}}, indent=4
    ).encode()
    target.write_bytes(original)
    backup = cs.merge_into_file(target, "claude-desktop", _entry(), force=False, now=NOW)
    assert backup == tmp_path / f"c.json.bak-{STAMP}"
    assert backup.read_bytes() == original
    doc = json.loads(target.read_text())
    assert doc["theme"] == "dark"
    assert doc["mcpServers"]["other"] == {"command": "x"}
    assert doc["mcpServers"]["capitalcom"] == _entry()


def test_merge_adds_missing_servers_key(tmp_path):
    target = tmp_path / "c.json"
    target.write_text('{"a": 1}')
    cs.merge_into_file(target, "vscode", _entry("vscode"), force=False, now=NOW)
    assert json.loads(target.read_text())["servers"]["capitalcom"]["type"] == "stdio"


def test_existing_entry_needs_force(tmp_path):
    target = tmp_path / "c.json"
    target.write_text('{"mcpServers": {"capitalcom": {"command": "old"}}}')
    before = target.read_bytes()
    with pytest.raises(cs.SetupError, match="--force"):
        cs.merge_into_file(target, "cursor", _entry(), force=False, now=NOW)
    assert target.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]
    backup = cs.merge_into_file(target, "cursor", _entry(), force=True, now=NOW)
    assert backup is not None
    assert json.loads(target.read_text())["mcpServers"]["capitalcom"] == _entry()


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b'{"mcpServers": {}, // c\n}',
        b'{"mcpServers": {},}',
        b'{"a": 1,}',
        b"[]",
        b'"str"',
        b"null",
        b'{"mcpServers": []}',
        b'{"mcpServers": null}',
        b'{"mcpServers": {}, "mcpServers": {"x": {}}}',
        b'{"a": NaN}',
        b'{"a": 1e400}',
        b'{"a": "\\ud800"}',
        b"\xef\xbb\xbf{}",
        b"\xff\xfe{}",
    ],
)
def test_refuses_and_leaves_file_untouched(tmp_path, content):
    target = tmp_path / "c.json"
    target.write_bytes(content)
    with pytest.raises(cs.SetupError):
        cs.merge_into_file(target, "cursor", _entry(), force=True, now=NOW)
    assert target.read_bytes() == content
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]


def test_refuses_directory(tmp_path):
    with pytest.raises(cs.SetupError):
        cs.merge_into_file(tmp_path, "cursor", _entry(), force=True, now=NOW)


def test_claude_code_is_not_a_file(tmp_path):
    with pytest.raises(cs.SetupError):
        cs.merge_into_file(tmp_path / "x.json", "claude-code", _entry(), force=False, now=NOW)


def test_symlink_target_is_preserved(tmp_path):
    real = tmp_path / "real.json"
    real.write_text("{}")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    cs.merge_into_file(link, "cursor", _entry(), force=False, now=NOW)
    assert link.is_symlink()
    assert "capitalcom" in json.loads(real.read_text())["mcpServers"]


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o600])
def test_file_mode_preserved(tmp_path, mode):
    target = tmp_path / "c.json"
    target.write_text("{}")
    target.chmod(mode)
    cs.merge_into_file(target, "cursor", _entry(), force=False, now=NOW)
    assert target.stat().st_mode & 0o777 == mode


def test_dangling_symlink_refused(tmp_path):
    link = tmp_path / "link.json"
    link.symlink_to(tmp_path / "missing" / "real.json")
    with pytest.raises(cs.SetupError, match="symlink target does not exist"):
        cs.merge_into_file(link, "cursor", _entry(), force=False, now=NOW)
    assert not (tmp_path / "missing").exists()
    assert [p.name for p in tmp_path.iterdir()] == ["link.json"]


def test_bad_backup_is_removed_and_refused(tmp_path, monkeypatch):
    target = tmp_path / "c.json"
    target.write_text("{}")

    def bad_copy(src, dst):
        Path(dst).write_bytes(b"garbage")

    monkeypatch.setattr(cs.shutil, "copy2", bad_copy)
    with pytest.raises(cs.SetupError, match="backup"):
        cs.merge_into_file(target, "cursor", _entry(), force=False, now=NOW)
    assert target.read_text() == "{}"
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]


def test_concurrent_change_is_refused(tmp_path, monkeypatch):
    target = tmp_path / "c.json"
    target.write_text("{}")
    real_copy = cs.shutil.copy2

    def copy_then_edit(src, dst):
        real_copy(src, dst)
        Path(src).write_text('{"edited": "meanwhile"}')

    monkeypatch.setattr(cs.shutil, "copy2", copy_then_edit)
    with pytest.raises(cs.SetupError, match="changed"):
        cs.merge_into_file(target, "cursor", _entry(), force=False, now=NOW)
    assert target.read_text() == '{"edited": "meanwhile"}'
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]


def test_claude_code_command_round_trips():
    e = _entry("claude-code", env_file="/Users/o'brien/.env")
    parts = shlex.split(cs.claude_code_command(e))
    assert parts[:4] == ["claude", "mcp", "add-json", "capitalcom"]
    assert parts[-2:] == ["--scope", "user"]
    assert json.loads(parts[4]) == e


# ---- one-click install links ------------------------------------------------


def test_cursor_link_roundtrip():
    entry = _entry("cursor")
    link = cs.cursor_link(entry)
    assert link.startswith(
        "cursor://anysphere.cursor-deeplink/mcp/install?name=capitalcom&config="
    )
    assert cs.decode_link(link) == entry


def test_vscode_link_roundtrip_and_web_wrapper():
    entry = _entry("vscode")
    link = cs.vscode_link(entry)
    assert link.startswith("vscode:mcp/install?")
    assert cs.decode_link(link) == {"name": "capitalcom", **entry}
    web = cs.vscode_link(entry, web=True)
    assert web.startswith("https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F")
    assert cs.decode_link(web) == {"name": "capitalcom", **entry}


def test_links_never_carry_credentials():
    for link in (
        cs.cursor_link(_entry("cursor")),
        cs.vscode_link(_entry("vscode")),
        cs.vscode_link(_entry("vscode"), web=True),
    ):
        assert "CAP_API" not in link
        assert "CAP_API" not in str(cs.decode_link(link))
        assert "env" not in cs.decode_link(link)


def test_too_deeply_nested_existing_file_is_refused_untouched(tmp_path):
    path = tmp_path / "c.json"
    raw = ("[" * 100000 + "]" * 100000).encode()
    path.write_bytes(raw)
    with pytest.raises(cs.SetupError):
        cs.merge_into_file(path, "cursor", {"command": "uvx"}, force=False, now=datetime(2026, 1, 1))
    assert path.read_bytes() == raw
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]


def test_nesting_that_only_breaks_serialising_is_refused_untouched(tmp_path, monkeypatch):
    path = tmp_path / "c.json"
    path.write_text('{"other": 1}\n')

    def boom(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(cs.json, "dumps", boom)
    with pytest.raises(cs.SetupError):
        cs.merge_into_file(path, "cursor", {"command": "uvx"}, force=False, now=datetime(2026, 1, 1))
    assert path.read_text() == '{"other": 1}\n'
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]
