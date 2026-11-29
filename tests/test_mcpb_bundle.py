"""Offline guards for the MCPB install bundle in mcpb/ (built and attached to releases by CI)."""

import importlib.util
import json
import re
import tomllib
from pathlib import Path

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
    spec.loader.exec_module(module)
    return module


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
        if path.is_file() and path.name != "uv.lock":
            text = path.read_text(encoding="utf-8")
            assert not secret_like.search(text), (
                f"{path.relative_to(ROOT)} looks like it has a secret"
            )


def test_entry_script_drops_empty_and_placeholder_values():
    server = _load_server()
    env = {
        "CAP_API_KEY": "",
        "CAP_IDENTIFIER": "   ",
        "CAP_API_PASSWORD": "${user_config.cap_api_password}",
        "CAP_ENV": "demo",
        "CAP_ALLOW_TRADING": "",
        "CAP_ALLOWED_EPICS": "${user_config.cap_allowed_epics}",
        "PATH": "/usr/bin",
    }
    server.clean_environment(env)
    assert env == {"CAP_ENV": "demo", "PATH": "/usr/bin"}


def test_entry_script_keeps_real_values_and_normalises_the_boolean():
    server = _load_server()
    env = {"CAP_API_KEY": "k", "CAP_ALLOW_TRADING": " True ", "CAP_ALLOWED_EPICS": "GOLD,BTCUSD"}
    server.clean_environment(env)
    assert env == {
        "CAP_API_KEY": "k",
        "CAP_ALLOW_TRADING": "true",
        "CAP_ALLOWED_EPICS": "GOLD,BTCUSD",
    }
    env = {"CAP_ALLOW_TRADING": "FALSE"}
    server.clean_environment(env)
    assert env == {"CAP_ALLOW_TRADING": "false"}


def test_entry_script_is_short_and_import_has_no_side_effects(monkeypatch):
    assert len((BUNDLE / "server.py").read_text(encoding="utf-8").splitlines()) < 30
    monkeypatch.setenv("CAP_API_KEY", "")
    _load_server()
    import os

    assert os.environ["CAP_API_KEY"] == ""


def test_entry_script_runs_the_stdio_entry_point(monkeypatch):
    server = _load_server()
    calls = []
    monkeypatch.setattr("capital_mcp.cli.main", lambda argv: calls.append(argv) or 0)
    assert server.main() == 0
    assert calls == [["run", "--transport", "stdio"]]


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
