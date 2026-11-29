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
    "CAP_WS_ENABLED": "cap_ws_enabled",
    "CAP_MAX_ORDERS_PER_DAY": "cap_max_orders_per_day",
    "CAP_MCPB_MAX_ORDER_SIZE": "cap_max_order_size",
    "CAP_MAX_OPEN_POSITIONS": "cap_max_open_positions",
    "CAP_DEFAULT_ACCOUNT_ID": "cap_default_account_id",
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


LIMIT_KEYS = ("cap_max_orders_per_day", "cap_max_order_size", "cap_max_open_positions")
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
    "CAP_WS_ENABLED": "",
    "CAP_MAX_ORDERS_PER_DAY": "",
    "CAP_MCPB_MAX_ORDER_SIZE": "",
    "CAP_MAX_OPEN_POSITIONS": "",
    "CAP_DEFAULT_ACCOUNT_ID": "",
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


def _carrier(name: str) -> str:
    """The bundle-only name a form value travels under (the SDK names are never form carriers)."""
    if name == "CAP_MCPB_MAX_ORDER_SIZE":
        return name
    return "CAP_MCPB_" + name[len("CAP_") :]


FORM_SDK_NAMES = {n for n in ENV_NAMES if n != "CAP_MCPB_MAX_ORDER_SIZE"}


def _prepared_config(values: dict[str, str], monkeypatch):
    """Send the form values under their carrier names; other names stay ambient."""
    carried = {(_carrier(n) if n in FORM_SDK_NAMES else n): v for n, v in values.items()}
    for name, value in {"CAP_ENV_FILE": "", **carried}.items():
        monkeypatch.setenv(name, value)  # monkeypatch restores everything the script changes
    _load_server().prepare_environment()
    config.reset_config()
    return config.get_config()


def _assert_safe_defaults(cfg):
    assert cfg.cap_env == config.CapEnv.DEMO
    assert cfg.cap_allow_trading is False
    assert cfg.allowed_epics_list == []
    assert not cfg.is_epic_allowed("GOLD")
    assert cfg.preview_single_use  # other keys not read either: the planted size 999 is not used
    assert cfg.effective_limits == _defaults(config.CapEnv.DEMO)
    for field in (cfg.cap_api_key, cfg.cap_identifier, cfg.cap_api_password):
        assert "planted" not in field


ERROR = "CAPITALCOM_MCP_BUNDLE_ERROR"


def _assert_safe_mode(cfg, env=config.CapEnv.DEMO):
    """A form problem: the form's environment, everything else off, nothing read from outside."""
    assert cfg.cap_env == env
    assert cfg.cap_allow_trading is False
    assert cfg.allowed_epics_list == []
    assert cfg.cap_ws_enabled is False
    assert cfg.effective_limits == _defaults(env)  # no limit set
    assert cfg.cap_default_account_id in (None, "")
    assert (cfg.cap_api_key, cfg.cap_identifier, cfg.cap_api_password) == ("", "", "")
    assert os.environ["CAPITALCOM_MCP_BUNDLE"] == "1"
    state = os.environ["CAPCTL_STATE_FILE"]
    assert "capital-cli" not in state and not Path(state).exists()


def _defaults(env):
    """The SDK's own default for each limit on `env`, every one reported as a default."""
    return {
        name: {"value": value, "source": "default"}
        for name, value in config.ENV_LIMIT_DEFAULTS[env].items()
    }


def test_blank_form_on_demo_gets_the_demo_defaults(ambient, monkeypatch):
    cfg = _prepared_config(BLANK, monkeypatch)
    assert {k: v["value"] for k, v in cfg.effective_limits.items()} == {
        "cap_max_orders_per_day": 200, "cap_max_open_positions": 10,
        "cap_max_position_size": 100000.0, "cap_max_working_order_size": 100000.0,
    }  # fmt: skip


def test_blank_form_on_live_keeps_the_strict_live_defaults(ambient, monkeypatch):
    cfg = _prepared_config({**BLANK, "CAP_ENV": "live"}, monkeypatch)
    assert cfg.cap_env == config.CapEnv.LIVE
    assert cfg.effective_limits == _defaults(config.CapEnv.LIVE)
    assert {k: v["value"] for k, v in cfg.effective_limits.items()} == {
        "cap_max_orders_per_day": 20, "cap_max_open_positions": 3,
        "cap_max_position_size": 1.0, "cap_max_working_order_size": 1.0,
    }  # fmt: skip


def test_form_limits_on_live_count_as_set(ambient, monkeypatch):
    values = {**BLANK, "CAP_ENV": "live", "CAP_MAX_OPEN_POSITIONS": "2"}
    cfg = _prepared_config(values, monkeypatch)
    assert cfg.effective_limits["cap_max_open_positions"] == {"value": 2, "source": "set"}
    assert cfg.effective_limits["cap_max_position_size"] == {"value": 1.0, "source": "default"}


def test_bundle_marker_is_set_and_survives_the_scrub(ambient, monkeypatch):
    monkeypatch.delenv("CAPITALCOM_MCP_BUNDLE", raising=False)
    _prepared_config(BLANK, monkeypatch)
    assert os.environ["CAPITALCOM_MCP_BUNDLE"] == "1"


def test_hint_titles_match_the_manifest_form():
    from capital_mcp.shaping import BUNDLE_FORM_FIELDS

    assert set(BUNDLE_FORM_FIELDS) == {
        "CAP_MAX_ORDERS_PER_DAY", "CAP_MAX_POSITION_SIZE", "CAP_MAX_WORKING_ORDER_SIZE",
        "CAP_MAX_OPEN_POSITIONS", "CAP_WS_ENABLED", "CAP_ALLOW_TRADING", "CAP_ALLOWED_EPICS",
        "CAP_DEFAULT_ACCOUNT_ID",
    }  # fmt: skip
    for setting, (key, title) in BUNDLE_FORM_FIELDS.items():
        assert MANIFEST["user_config"][key]["title"] == title, setting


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
    assert user_config["cap_ws_enabled"]["type"] == "boolean"
    assert user_config["cap_ws_enabled"]["default"] is True
    assert user_config["cap_ws_enabled"]["title"] == "Live streaming"
    for key in LIMIT_KEYS + ("cap_default_account_id",):
        assert user_config[key]["type"] == "string" and user_config[key]["default"] == ""
        assert user_config[key]["description"].startswith("(advanced)"), key
    assert "sensitive" not in user_config["cap_env"]


def test_env_maps_every_variable_to_an_existing_user_config_entry():
    env = MANIFEST["server"]["mcp_config"]["env"]
    assert env == {_carrier(name): f"${{user_config.{key}}}" for name, key in ENV_NAMES.items()}
    assert not set(env) & {"CAP_ENV", "CAP_API_KEY", "CAP_ALLOW_TRADING", "CAP_WS_ENABLED"}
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


EMPTY_EPICS = (
    '"Allow trading" is on but "Allowed EPICs" is empty. Add the markets you want to trade, or ALL.'
)


@pytest.mark.parametrize("epics", ["", "  ", " , ", "${user_config.cap_allowed_epics}"])
def test_trading_on_with_empty_epics_starts_safe_and_reports_it(ambient, monkeypatch, capsys, epics):
    values = {**BLANK, "CAP_ENV": "demo", "CAP_ALLOW_TRADING": "true", "CAP_ALLOWED_EPICS": epics}
    _assert_safe_mode(_prepared_config(values, monkeypatch))
    assert os.environ[ERROR] == EMPTY_EPICS
    assert EMPTY_EPICS in capsys.readouterr().err


def test_a_form_problem_keeps_the_live_environment_and_turns_everything_off(ambient, monkeypatch):
    values = {**BLANK, "CAP_ENV": "live", "CAP_ALLOW_TRADING": "true", "CAP_ALLOWED_EPICS": "ALL",
              "CAP_API_KEY": "k", "CAP_IDENTIFIER": "me", "CAP_API_PASSWORD": "p",
              "CAP_DEFAULT_ACCOUNT_ID": "A1", "CAP_MAX_OPEN_POSITIONS": "5",
              "CAP_MAX_ORDERS_PER_DAY": "abc"}  # fmt: skip
    _assert_safe_mode(_prepared_config(values, monkeypatch), env=config.CapEnv.LIVE)
    assert os.environ[ERROR] == 'Bundle setting "Max orders per day" must be a positive whole number.'
    for name in LIMIT_VARS:
        assert name not in os.environ, name


def test_an_inherited_bundle_error_is_cleared_on_a_good_form(ambient, monkeypatch):
    monkeypatch.setenv(ERROR, "planted problem")
    _assert_safe_defaults(_prepared_config(BLANK, monkeypatch))
    assert ERROR not in os.environ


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
    # Not demo or live: a form problem naming the field, on demo with everything off.
    _assert_safe_mode(_prepared_config({**values, "CAP_ENV": "production"}, monkeypatch))
    assert os.environ[ERROR] == '"Environment" must be demo or live.'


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


def _state_path(tmp_path):
    return tmp_path / "home" / ".config" / "capital-mcp" / "bundle-state.json"


def test_manifest_has_documentation_and_support_urls():
    assert MANIFEST["documentation"] == (
        "https://github.com/SimonTarara62/capitalcom-mcp-server/wiki/Bundle-Settings"
    )
    assert MANIFEST["support"] == "https://github.com/SimonTarara62/capitalcom-mcp-server/issues"


def test_basic_fields_come_before_advanced_ones():
    fields = MANIFEST["user_config"]
    keys = list(fields)
    advanced = [k for k in keys if fields[k]["description"].startswith("(advanced)")]
    assert advanced and keys[-len(advanced) :] == advanced


def test_size_help_warns_about_live_and_fx_units():
    text = MANIFEST["user_config"]["cap_max_order_size"]["description"]
    assert "LIVE" in text and "real-money" in text.lower() and "1000" in text


def test_ambient_cap_variables_are_scrubbed(ambient, monkeypatch, tmp_path):
    for name, value in {
        "CAP_MAX_ORDERS_PER_DAY": "9999", "CAP_DRY_RUN": "false",
        "CAP_REQUIRE_EXPLICIT_CONFIRM": "false", "CAPCTL_STATE_FILE": "/shared/state.json",
        "CAP_PREVIEW_REUSE": "allow", "CAPCTL_OTHER": "x", "CAP_MAX_POSITION_SIZE": "999",
        "CAP_MAX_WORKING_ORDER_SIZE": "999",
    }.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    _prepared_config(
        {k: v for k, v in BLANK.items() if k != "CAP_WS_ENABLED"}, monkeypatch
    )  # the form's own variables are kept; everything else is dropped
    ours = {
        "CAP_API_KEY", "CAP_IDENTIFIER", "CAP_API_PASSWORD", "CAP_ENV", "CAP_ALLOW_TRADING",
        "CAP_ALLOWED_EPICS", "CAP_WS_ENABLED", "CAP_ENV_FILE", "CAPCTL_STATE_FILE",
    }  # fmt: skip
    assert not [n for n in os.environ if n.startswith("CAP_MCPB_")]
    left = {n for n in os.environ if n.startswith(("CAP_", "CAPCTL_"))}
    assert left == ours
    assert os.environ["CAP_WS_ENABLED"] == "true"
    assert os.environ["CAPCTL_STATE_FILE"] == str(_state_path(tmp_path))
    assert "PATH" in os.environ


def test_non_cap_variables_are_untouched(ambient, monkeypatch):
    monkeypatch.setenv("TMPDIR_LIKE", "keep")
    _prepared_config(BLANK, monkeypatch)
    assert os.environ["TMPDIR_LIKE"] == "keep" and os.environ["HOME"]


def test_state_file_is_private_and_its_directory_0700(ambient, monkeypatch, tmp_path):
    _prepared_config(BLANK, monkeypatch)
    state = _state_path(tmp_path)
    assert os.environ["CAPCTL_STATE_FILE"] == str(state)
    assert state.parent.is_dir() and (state.parent.stat().st_mode & 0o777) == 0o700


def test_state_directory_loose_mode_is_tightened(ambient, monkeypatch, tmp_path):
    state = _state_path(tmp_path)
    state.parent.mkdir(parents=True)
    state.parent.chmod(0o755)
    _prepared_config(BLANK, monkeypatch)
    assert (state.parent.stat().st_mode & 0o777) == 0o700


@pytest.mark.parametrize(
    "value,expected",
    [("", "true"), ("true", "true"), ("TRUE", "true"), ("false", "false"), (" false ", "false"),
     ("${user_config.cap_ws_enabled}", "true"), ("0", "true"), ("no", "true")],
)  # fmt: skip
def test_streaming_on_unless_exactly_false(ambient, monkeypatch, value, expected):
    _prepared_config({**BLANK, "CAP_WS_ENABLED": value}, monkeypatch)
    assert os.environ["CAP_WS_ENABLED"] == expected


LIMIT_VARS = (
    "CAP_MAX_ORDERS_PER_DAY", "CAP_MAX_OPEN_POSITIONS", "CAP_MAX_POSITION_SIZE",
    "CAP_MAX_WORKING_ORDER_SIZE", "CAP_MCPB_MAX_ORDER_SIZE", "CAP_DEFAULT_ACCOUNT_ID",
)  # fmt: skip


def test_blank_and_placeholder_limits_leave_variables_unset(ambient, monkeypatch):
    for values in (BLANK, PLACEHOLDERS):
        _prepared_config(values, monkeypatch)
        for name in LIMIT_VARS:
            assert name not in os.environ, name


def test_numeric_limits_are_passed_on(ambient, monkeypatch):
    values = {**BLANK, "CAP_MAX_ORDERS_PER_DAY": " 50 ", "CAP_MAX_OPEN_POSITIONS": "7",
              "CAP_MCPB_MAX_ORDER_SIZE": "1000", "CAP_DEFAULT_ACCOUNT_ID": " ACC1 "}  # fmt: skip
    _prepared_config(values, monkeypatch)
    assert os.environ["CAP_MAX_ORDERS_PER_DAY"] == "50"
    assert os.environ["CAP_MAX_OPEN_POSITIONS"] == "7"
    assert os.environ["CAP_MAX_POSITION_SIZE"] == "1000"
    assert os.environ["CAP_MAX_WORKING_ORDER_SIZE"] == "1000"
    assert "CAP_MCPB_MAX_ORDER_SIZE" not in os.environ
    assert os.environ["CAP_DEFAULT_ACCOUNT_ID"] == "ACC1"


def test_fractional_size_is_accepted(ambient, monkeypatch):
    _prepared_config({**BLANK, "CAP_MCPB_MAX_ORDER_SIZE": "0.5"}, monkeypatch)
    assert os.environ["CAP_MAX_POSITION_SIZE"] == "0.5"


@pytest.mark.parametrize(
    "name,key",
    [("CAP_MAX_ORDERS_PER_DAY", "cap_max_orders_per_day"),
     ("CAP_MAX_OPEN_POSITIONS", "cap_max_open_positions"),
     ("CAP_MCPB_MAX_ORDER_SIZE", "cap_max_order_size")],
)  # fmt: skip
@pytest.mark.parametrize("bad", ["0", "-1", "abc", "1e400", "nan", "inf", "1_0", "0x10"])
def test_bad_numbers_start_safe_and_name_the_field(ambient, monkeypatch, capsys, name, key, bad):
    _assert_safe_mode(_prepared_config({**BLANK, name: bad}, monkeypatch))
    title = MANIFEST["user_config"][key]["title"]
    kind = "number" if key == "cap_max_order_size" else "whole number"
    assert os.environ[ERROR] == f'Bundle setting "{title}" must be a positive {kind}.'
    assert bad not in os.environ[ERROR] or bad in ("0", "-1")  # the raw value is never echoed
    assert capsys.readouterr().err.strip() == os.environ[ERROR]  # also in the client's log


@pytest.mark.parametrize("bad", ["2.5", "1e3"])
def test_counts_must_be_whole_numbers(ambient, monkeypatch, bad):
    _assert_safe_mode(_prepared_config({**BLANK, "CAP_MAX_ORDERS_PER_DAY": bad}, monkeypatch))
    assert "Max orders per day" in os.environ[ERROR]


def test_non_ascii_digits_are_rejected(ambient, monkeypatch):
    for name in ("CAP_MAX_ORDERS_PER_DAY", "CAP_MCPB_MAX_ORDER_SIZE"):
        _assert_safe_mode(_prepared_config({**BLANK, name: "\u0661\u0662\u0663"}, monkeypatch))
        assert os.environ[ERROR].startswith("Bundle setting")


def test_secret_in_a_limit_field_is_not_echoed(ambient, monkeypatch, capsys):
    _prepared_config({**BLANK, "CAP_MAX_OPEN_POSITIONS": "s3cretpasteD"}, monkeypatch)
    assert "s3cretpasteD" not in os.environ[ERROR]
    assert "s3cretpasteD" not in capsys.readouterr().err


AMBIENT_SDK = {
    "CAP_ENV": "live", "CAP_ALLOW_TRADING": "true", "CAP_ALLOWED_EPICS": "ALL",
    "CAP_MAX_ORDERS_PER_DAY": "999999", "CAP_MAX_OPEN_POSITIONS": "999999",
    "CAP_MAX_POSITION_SIZE": "1e9", "CAP_MAX_WORKING_ORDER_SIZE": "1e9",
    "CAP_DEFAULT_ACCOUNT_ID": "X", "CAP_WS_ENABLED": "false", "CAP_API_KEY": "ambient-key",
    "CAP_IDENTIFIER": "ambient@example.invalid", "CAP_API_PASSWORD": "ambient-password",
    "CAP_API_KEY_CMD": "echo ambient",
}  # fmt: skip


def test_form_keys_absent_never_fall_back_to_ambient_sdk_names(ambient, monkeypatch):
    for name, value in AMBIENT_SDK.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CAP_ENV_FILE", "")
    _load_server().prepare_environment()  # no CAP_MCPB_* carrier at all
    config.reset_config()
    cfg = config.get_config()
    _assert_safe_defaults(cfg)
    assert (cfg.cap_api_key, cfg.cap_identifier, cfg.cap_api_password) == ("", "", "")
    assert os.environ["CAP_WS_ENABLED"] == "true"
    for name in LIMIT_VARS:
        assert name not in os.environ, name
    assert "CAP_API_KEY_CMD" not in os.environ


def test_state_directory_failure_starts_safe_and_reports_it(ambient, monkeypatch, tmp_path, capsys):
    (tmp_path / "home" / ".config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / ".config").chmod(0o500)
    try:
        cfg = _prepared_config({**BLANK, "CAP_ALLOW_TRADING": "true", "CAP_ALLOWED_EPICS": "ALL"}, monkeypatch)
    finally:
        (tmp_path / "home" / ".config").chmod(0o700)
    _assert_safe_mode(cfg)
    assert str(tmp_path / "home" / ".config" / "capital-mcp") in os.environ[ERROR]
    assert capsys.readouterr().out == ""  # stdout is the MCP channel


def test_symlinked_state_directory_is_refused(ambient, monkeypatch, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "home" / ".config" / "capital-mcp"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    _assert_safe_mode(_prepared_config(BLANK, monkeypatch))
    assert "symbolic link" in os.environ[ERROR]
    assert not list(target.iterdir())
    _assert_folder_advice()


FOLDER_ADVICE = "Fix the folder, then restart the extension."


def _assert_folder_advice():
    """A state-folder problem is not fixed in the form: the advice says to fix the folder."""
    from capital_mcp.shaping import bundle_error

    assert os.environ[ERROR].endswith(FOLDER_ADVICE)
    message = bundle_error()
    assert message == os.environ[ERROR]
    assert "Change it in the extension's settings" not in message


def test_state_directory_failure_advises_fixing_the_folder(ambient, monkeypatch, tmp_path):
    (tmp_path / "home" / ".config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / ".config").chmod(0o500)
    try:
        _prepared_config(BLANK, monkeypatch)
    finally:
        (tmp_path / "home" / ".config").chmod(0o700)
    assert os.environ[ERROR].startswith("Cannot create the bundle state directory")
    _assert_folder_advice()


ENV_PROBLEM = '"Environment" must be demo or live.'


@pytest.mark.parametrize("typo", ["lvie", "production", "demo live", "réel"])
def test_environment_typo_starts_safe_on_demo_and_names_the_field(ambient, monkeypatch, capsys, typo):
    values = {**BLANK, "CAP_ENV": typo, "CAP_ALLOW_TRADING": "true", "CAP_ALLOWED_EPICS": "ALL",
              "CAP_MAX_ORDERS_PER_DAY": "5"}  # fmt: skip
    _assert_safe_mode(_prepared_config(values, monkeypatch))  # demo, trading off
    assert os.environ["CAP_ENV"] == "demo"
    assert os.environ[ERROR] == ENV_PROBLEM
    assert capsys.readouterr().err.strip() == ENV_PROBLEM
    from capital_mcp.shaping import bundle_error

    assert bundle_error() == (
        f"{ENV_PROBLEM} Change it in the extension's settings, then restart the extension."
    )


@pytest.mark.parametrize(("value", "env"), [(" LIVE ", config.CapEnv.LIVE), ("Demo", config.CapEnv.DEMO),
                                            ("", config.CapEnv.DEMO)])  # fmt: skip
def test_environment_is_trimmed_and_case_insensitive(ambient, monkeypatch, value, env):
    cfg = _prepared_config({**BLANK, "CAP_ENV": value}, monkeypatch)
    assert cfg.cap_env == env
    assert ERROR not in os.environ


def test_limit_help_texts_warn_about_live_risk():
    for key in LIMIT_KEYS:
        text = MANIFEST["user_config"][key]["description"]
        assert "LIVE" in text and "real-money" in text, key


def test_streaming_help_is_accurate():
    text = MANIFEST["user_config"]["cap_ws_enabled"]["description"]
    assert text.startswith("Stream live prices and candles, and watch price alerts; read-only")
    assert "account updates" not in text


def test_manifest_documentation_page_exists_and_names_every_field():
    slug = MANIFEST["documentation"].rsplit("/wiki/", 1)[1]
    page = (ROOT / "wiki" / f"{slug}.md").read_text(encoding="utf-8")
    for key, spec in MANIFEST["user_config"].items():
        assert spec["title"] in page, f"{key}: {spec['title']!r} missing from the wiki page"
