"""Offline guards for the MCPB install bundle in mcpb/ (built and attached to releases by CI)."""

import importlib.util
import json
import os
import re
import sys
import tomllib
from pathlib import Path

import pytest
from capital_cli.core import config

import capital_mcp

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "mcpb"
MANIFEST = json.loads((BUNDLE / "manifest.json").read_text(encoding="utf-8"))
SECRETS = ("cap_api_key", "cap_api_password")
ENV_NAMES = {
    "CAP_API_KEY": "cap_api_key",
    "CAP_IDENTIFIER": "cap_identifier",
    "CAP_API_PASSWORD": "cap_api_password",
    "CAP_ENV": "cap_env",
    "CAP_ALLOW_TRADING": "cap_allow_trading",
    "CAP_ALLOWED_EPICS": "cap_allowed_epics",
}


def _load_server():
    spec = importlib.util.spec_from_file_location("mcpb_server", BUNDLE / "server.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # never leave a __pycache__ inside mcpb/
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


PLANTED = (
    "CAP_ENV=live\nCAP_ALLOW_TRADING=true\nCAP_ALLOWED_EPICS=ALL\n"
    "CAP_API_KEY=planted-key\nCAP_IDENTIFIER=planted@example.invalid\n"
    "CAP_API_PASSWORD=planted-password\nCAP_PREVIEW_REUSE=allow\nCAP_MAX_POSITION_SIZE=999\n"
)
BLANK = {
    "CAP_API_KEY": "",
    "CAP_IDENTIFIER": "",
    "CAP_API_PASSWORD": "",
    "CAP_ENV": "",
    "CAP_ALLOW_TRADING": "",
    "CAP_ALLOWED_EPICS": "",
}
PLACEHOLDERS = {name: f"${{user_config.{key}}}" for name, key in ENV_NAMES.items()}


@pytest.fixture
def ambient(tmp_path, monkeypatch):
    """A fake HOME and cwd, both holding an env file that would enable live trading on ALL."""
    home, cwd = tmp_path / "home", tmp_path / "cwd"
    (home / ".config" / "capital-cli").mkdir(parents=True)
    cwd.mkdir()
    (home / ".config" / "capital-cli" / ".env").write_text(PLANTED, encoding="utf-8")
    (cwd / ".env").write_text(PLANTED, encoding="utf-8")
    for name in list(os.environ):
        if name.startswith("CAP_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(cwd)
    yield
    config.reset_config()


def _prepared_config(values: dict[str, str], monkeypatch):
    for name, value in {"CAP_ENV_FILE": "", **values}.items():
        monkeypatch.setenv(name, value)  # monkeypatch restores everything the script changes
    _load_server().prepare_environment()
    config.reset_config()
    return config.get_config()


def _assert_safe_defaults(cfg):
    assert cfg.cap_env == config.CapEnv.DEMO
    assert cfg.cap_allow_trading is False
    assert cfg.allowed_epics_list == []
    assert not cfg.is_epic_allowed("GOLD")
    assert cfg.preview_single_use and cfg.cap_max_position_size == 1.0  # other keys not read either
    for field in (cfg.cap_api_key, cfg.cap_identifier, cfg.cap_api_password):
        assert "planted" not in field


def test_manifest_required_keys_and_identity():
    assert MANIFEST["manifest_version"] == "0.4"
    assert MANIFEST["name"] == "capitalcom-mcp"
    assert MANIFEST["display_name"] == "Capital.com MCP (unofficial)"
    assert MANIFEST["description"].startswith("Unofficial")
    assert MANIFEST["license"] == "Apache-2.0"
    assert MANIFEST["author"]["name"] == "Simon Tarara"
    assert MANIFEST["repository"]["url"].startswith("https://github.com/SimonTarara62/")
    assert MANIFEST["compatibility"] == {
        "platforms": ["darwin", "win32", "linux"],
        "runtimes": {"python": ">=3.11"},
    }


def test_author_comes_from_pyproject():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^authors = \[\{name = "([^"]+)"', text, re.MULTILINE)
    assert match and MANIFEST["author"]["name"] == match.group(1)


def test_version_matches_package():
    assert MANIFEST["version"] == capital_mcp.__version__


def test_bundle_pyproject_pins_exactly_the_package_version():
    text = (BUNDLE / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "capitalcom-mcp-bundle"' in text
    assert 'requires-python = ">=3.11"' in text
    assert re.findall(r"capitalcom-mcp[=<>~!]+[0-9][^\"]*", text) == [
        f"capitalcom-mcp=={capital_mcp.__version__}"
    ]


def test_server_block_launches_with_uv():
    server = MANIFEST["server"]
    assert server["type"] == "uv"
    assert server["entry_point"] == "server.py"
    cfg = server["mcp_config"]
    assert cfg["command"] == "uv"
    assert cfg["args"] == ["run", "--directory", "${__dirname}", "server.py"]
    assert (BUNDLE / server["entry_point"]).is_file()


def test_user_config_entries_are_documented_and_secrets_masked():
    user_config = MANIFEST["user_config"]
    assert set(user_config) == set(ENV_NAMES.values())
    for key, entry in user_config.items():
        assert entry["title"] and entry["description"], key
    for key in SECRETS:
        assert user_config[key]["sensitive"] is True
        assert user_config[key]["required"] is True
    assert user_config["cap_identifier"]["required"] is True
    assert user_config["cap_env"]["default"] == "demo"
    assert user_config["cap_allow_trading"] == {
        **user_config["cap_allow_trading"],
        "type": "boolean",
        "default": False,
    }
    assert user_config["cap_allowed_epics"]["default"] == ""
    assert "sensitive" not in user_config["cap_env"]


def test_env_maps_every_variable_to_an_existing_user_config_entry():
    env = MANIFEST["server"]["mcp_config"]["env"]
    assert env == {name: f"${{user_config.{key}}}" for name, key in ENV_NAMES.items()}
    referenced = set(re.findall(r"\$\{user_config\.([a-z_]+)\}", json.dumps(env)))
    assert referenced <= set(MANIFEST["user_config"])


def test_no_file_in_bundle_contains_a_credential_value():
    secret_like = re.compile(
        r"(CAP_(API_KEY|API_PASSWORD|IDENTIFIER)\s*=\s*[^\s$\"']+)"
        r"|([A-Za-z0-9]{32,})"
        r"|([\w.+-]+@[\w-]+\.[\w.]+)"
    )
    for path in sorted(BUNDLE.rglob("*")):
        if path.is_file() and path.suffix in {".json", ".toml", ".py", ".md", ".mcpbignore"}:
            text = path.read_text(encoding="utf-8")
            assert not secret_like.search(text), (
                f"{path.relative_to(ROOT)} looks like it has a secret"
            )


def test_all_empty_values_never_reach_an_ambient_env_file(ambient, monkeypatch):
    cfg = _prepared_config(BLANK, monkeypatch)
    _assert_safe_defaults(cfg)
    assert (cfg.cap_api_key, cfg.cap_identifier, cfg.cap_api_password) == ("", "", "")


def test_all_placeholder_values_never_reach_an_ambient_env_file(ambient, monkeypatch):
    cfg = _prepared_config(PLACEHOLDERS, monkeypatch)
    _assert_safe_defaults(cfg)
    assert (cfg.cap_api_key, cfg.cap_identifier, cfg.cap_api_password) == ("", "", "")


def test_unset_variables_never_reach_an_ambient_env_file(ambient, monkeypatch):
    _assert_safe_defaults(_prepared_config({}, monkeypatch))


def test_ambient_credential_commands_are_ignored(ambient, monkeypatch):
    values = {**BLANK, "CAP_API_KEY_CMD": "echo planted-key"}
    cfg = _prepared_config(values, monkeypatch)
    _assert_safe_defaults(cfg)
    assert "CAP_API_KEY_CMD" not in os.environ


def test_ambient_env_file_variable_is_replaced(ambient, monkeypatch, tmp_path):
    other = tmp_path / "other.env"
    other.write_text(PLANTED, encoding="utf-8")
    _assert_safe_defaults(_prepared_config({**BLANK, "CAP_ENV_FILE": str(other)}, monkeypatch))


def test_trading_on_with_empty_epics_fails_closed(ambient, monkeypatch):
    values = {**BLANK, "CAP_ENV": "demo", "CAP_ALLOW_TRADING": "true"}
    with pytest.raises(config.ConfigError, match="CAP_ALLOWED_EPICS is empty"):
        _prepared_config(values, monkeypatch)


def test_trading_on_with_listed_epics_is_scoped_to_them(ambient, monkeypatch):
    values = {**BLANK, "CAP_ALLOW_TRADING": " True ", "CAP_ALLOWED_EPICS": "GOLD"}
    cfg = _prepared_config(values, monkeypatch)
    assert cfg.cap_env == config.CapEnv.DEMO
    assert cfg.is_epic_allowed("GOLD") and not cfg.is_epic_allowed("BTCUSD")


@pytest.mark.parametrize("odd", ["yes", "1", "on", "TRUE.", "maybe", "false"])
def test_unrecognised_trading_values_do_not_enable_trading(ambient, monkeypatch, odd):
    values = {**BLANK, "CAP_ALLOW_TRADING": odd, "CAP_ALLOWED_EPICS": "GOLD"}
    cfg = _prepared_config(values, monkeypatch)
    assert cfg.cap_allow_trading is False


def test_real_values_are_kept_and_live_needs_the_exact_word(ambient, monkeypatch):
    values = {**BLANK, "CAP_API_KEY": "k", "CAP_IDENTIFIER": "me", "CAP_API_PASSWORD": "p",
              "CAP_ENV": " Live "}  # fmt: skip
    cfg = _prepared_config(values, monkeypatch)
    assert cfg.cap_env == config.CapEnv.LIVE
    assert (cfg.cap_api_key, cfg.cap_identifier, cfg.cap_api_password) == ("k", "me", "p")
    with pytest.raises(config.ConfigError):
        _prepared_config({**values, "CAP_ENV": "production"}, monkeypatch)


def test_manifest_wording_warns_about_live_and_trading_gate():
    cfg = MANIFEST["user_config"]
    assert "REAL MONEY" in cfg["cap_env"]["description"]
    assert "Allowed EPICs" in cfg["cap_allow_trading"]["description"]


def test_bundle_ignores_bytecode_and_lock_files():
    lines = (BUNDLE / ".mcpbignore").read_text(encoding="utf-8").split()
    assert {"__pycache__/", "*.pyc", ".venv/", "uv.lock"} <= set(lines)


def test_entry_script_import_has_no_side_effects(monkeypatch):
    monkeypatch.setenv("CAP_API_KEY", "")
    monkeypatch.delenv("CAP_ENV_FILE", raising=False)
    _load_server()
    assert os.environ["CAP_API_KEY"] == ""
    assert "CAP_ENV_FILE" not in os.environ


def test_entry_script_runs_the_stdio_entry_point(monkeypatch):
    server = _load_server()
    calls = []
    monkeypatch.setattr(server, "prepare_environment", lambda: calls.append("prepare"))
    monkeypatch.setattr("capital_mcp.cli.main", lambda argv: calls.append(argv) or 0)
    assert server.main() == 0
    assert calls == ["prepare", ["run", "--transport", "stdio"]]


def test_mcpb_is_not_shipped_in_wheel_or_sdist():
    """Packaging is an explicit package list with no MANIFEST.in, so only capital_mcp ships.

    Cheaper than building in a test (needs setuptools and network); checked once by hand with a
    real `python -m build`: no `mcpb/` path in the wheel or sdist.
    """
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    setuptools_cfg = pyproject["tool"]["setuptools"]
    assert setuptools_cfg["packages"] == ["capital_mcp"]
    assert not any(key in setuptools_cfg for key in ("package-data", "include-package-data"))
    assert not (ROOT / "MANIFEST.in").exists()


def test_stale_bundle_temp_files_are_removed_and_fresh_ones_kept(monkeypatch, tmp_path):
    import time

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    old = tmp_path / "capitalcom-mcp-bundle-old.env"
    fresh = tmp_path / "capitalcom-mcp-bundle-fresh.env"
    other = tmp_path / "unrelated-old.env"
    for f in (old, fresh, other):
        f.write_text("")
    stale = time.time() - 2 * 86400
    os.utime(old, (stale, stale))
    os.utime(other, (stale, stale))
    _prepared_config(BLANK, monkeypatch)
    assert not old.exists()
    assert fresh.exists() and other.exists()
    created = Path(os.environ["CAP_ENV_FILE"])
    assert created.name.startswith("capitalcom-mcp-bundle-") and created.parent == tmp_path
