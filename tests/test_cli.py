import json
import os
import stat
from types import SimpleNamespace

import pytest

from capital_mcp import cli


@pytest.fixture(autouse=True)
def _isolated_default_env(monkeypatch, tmp_path_factory):
    """Never read the real home: default path -> a missing file; restore CAP_ENV_FILE afterwards."""
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", tmp_path_factory.mktemp("home") / "absent.env")
    monkeypatch.delenv("CAP_ENV_FILE", raising=False)


def _fake_cfg(**over):
    base = {
        "cap_env": SimpleNamespace(value="demo"),
        "cap_api_key": "abcd1234",
        "cap_identifier": "me@example.com",
        "cap_api_password": "sekret",
        "cap_allow_trading": False,
        "cap_allowed_epics": "",
        "cap_ws_enabled": False,
        "cap_dry_run": False,
        "cap_preview_reuse": SimpleNamespace(value="block"),
        "cap_max_position_size": 1.0,
        "cap_max_working_order_size": 1.0,
        "cap_max_open_positions": 3,
        "cap_max_orders_per_day": 20,
        "cap_require_explicit_confirm": True,
        "base_url": "https://demo-api-capital.backend-capital.com",
    }
    base.update(over)
    sources = base.pop("limit_sources", {})
    base["effective_limits"] = {
        name: {"value": base[name], "source": sources.get(name, "default")}
        for name in (
            "cap_max_orders_per_day", "cap_max_open_positions",
            "cap_max_position_size", "cap_max_working_order_size",
        )
    }  # fmt: skip
    return SimpleNamespace(**base)


@pytest.mark.parametrize("command", ["config", "doctor"])
def test_config_and_doctor_print_each_limit_with_its_source(monkeypatch, capsys, command):
    cfg = _fake_cfg(cap_max_open_positions=7, limit_sources={"cap_max_open_positions": "set"})
    monkeypatch.setattr(cli, "_load_config", lambda: cfg)
    assert cli.main([command]) == 0
    lines = capsys.readouterr().out.splitlines()

    def line(name):
        return next(x for x in lines if x.strip().startswith(name + " "))

    assert line("max_open_positions").endswith("= 7 (set)")
    assert line("max_orders_per_day").endswith("= 20 (default)")
    assert line("max_position_size").endswith("= 1.0 (default)")
    assert line("max_working_order_size").endswith("= 1.0 (default)")


@pytest.mark.parametrize(
    ("env", "expected"),
    [("demo", ["200 (default)", "10 (default)", "100000.0 (default)"]),
     ("live", ["20 (default)", "3 (default)", "1.0 (default)"])],
)  # fmt: skip
def test_config_shows_the_sdk_environment_defaults(monkeypatch, tmp_path, capsys, env, expected):
    _real_config_env(monkeypatch, tmp_path)
    monkeypatch.setenv("CAP_ENV", env)
    for name in ("CAP_MAX_ORDERS_PER_DAY", "CAP_MAX_OPEN_POSITIONS", "CAP_MAX_POSITION_SIZE",
                 "CAP_MAX_WORKING_ORDER_SIZE"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    assert cli.cmd_config(cli.build_parser().parse_args(["config"])) == 0
    out = capsys.readouterr().out
    for text in expected:
        assert text in out


def test_build_parser_defaults():
    args = cli.build_parser().parse_args(["run"])
    assert args.command == "run"
    assert args.transport is None


def test_run_uses_env_transport(monkeypatch):
    monkeypatch.setenv("CAP_MCP_TRANSPORT", "http")
    monkeypatch.setenv("CAP_MCP_PORT", "9000")
    captured = {}

    def fake_run(**kwargs):
        captured.update(kwargs)

    import capital_mcp.server as server
    monkeypatch.setattr(server.mcp, "run", fake_run)
    cli.main(["run"])  # no flags -> env wins
    assert captured["transport"] == "http"
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 9000


def test_run_stdio_passes_only_transport(monkeypatch):
    captured = {}
    import capital_mcp.server as server
    monkeypatch.setattr(server.mcp, "run", lambda **k: captured.update(k))
    cli.main(["run", "--transport", "stdio"])
    assert captured == {"transport": "stdio"}


def test_init_writes_0600_env_file(tmp_path, monkeypatch):
    target = tmp_path / "cfg" / ".env"
    written = cli.write_env_file(
        target, env="demo", api_key="my-key", identifier="me@example.com", api_password="api-pass"
    )
    assert written == target
    content = target.read_text()
    assert "CAP_API_KEY=my-key" in content
    assert "CAP_ENV=demo" in content
    mode = stat.S_IMODE(os.stat(target).st_mode)
    assert mode == 0o600


posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")


@posix_only
def test_write_env_file_new_file_is_0600_and_new_dir_0700(tmp_path):
    target = tmp_path / "newdir" / ".env"
    cli.write_env_file(target, env="demo", api_key="k", identifier="i", api_password="p")
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(target.parent).st_mode) == 0o700


@posix_only
def test_write_env_file_tightens_existing_0644_file(tmp_path):
    target = tmp_path / ".env"
    target.write_text("old")
    target.chmod(0o644)
    tmp_path.chmod(0o755)
    cli.write_env_file(target, env="demo", api_key="k", identifier="i", api_password="p")
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
    assert "CAP_API_KEY=k" in target.read_text()
    assert stat.S_IMODE(os.stat(tmp_path).st_mode) == 0o755  # existing dir untouched


@posix_only
def test_write_env_file_is_0600_before_the_chmod(tmp_path, monkeypatch):
    target = tmp_path / ".env"
    seen = {}
    real_chmod = type(target).chmod

    def spy(self, mode, *a, **k):
        seen["mode_before_chmod"] = stat.S_IMODE(os.stat(self).st_mode)
        return real_chmod(self, mode, *a, **k)

    monkeypatch.setattr(type(target), "chmod", spy)
    cli.write_env_file(target, env="demo", api_key="k", identifier="i", api_password="p")
    assert seen["mode_before_chmod"] == 0o600


def test_doctor_and_config_never_print_the_raw_credentials(monkeypatch, capsys):
    key, ident, pw = "KEY-zq81-distinct", "ident-zq82@distinct.example", "PW-zq83-distinct"
    for k, v in {
        "CAP_API_KEY": key,
        "CAP_IDENTIFIER": ident,
        "CAP_API_PASSWORD": pw,
        "CAP_ENV": "demo",
    }.items():
        monkeypatch.setenv(k, v)
    for k in ("CAP_ENV_FILE", "CAP_API_KEY_CMD", "CAP_IDENTIFIER_CMD", "CAP_API_PASSWORD_CMD"):
        monkeypatch.delenv(k, raising=False)
    from capital_cli.core import config as core_config

    monkeypatch.setattr(core_config, "_config", None)
    for argv in (["doctor"], ["config"]):
        assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "Configuration loaded" in out and "Effective configuration" in out
    for raw in (key, ident, pw):
        assert raw not in out


def test_doctor_reports_missing(monkeypatch, capsys):
    from capital_cli.core.errors import ConfigMissingError

    def boom():
        raise ConfigMissingError("Missing CAP_API_KEY")

    monkeypatch.setattr(cli, "_load_config", boom)
    rc = cli.cmd_doctor(cli.build_parser().parse_args(["doctor"]))
    out = capsys.readouterr().out
    assert rc == 1
    assert "Missing" in out
    assert "init" in out


def test_doctor_login_success(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_config", _fake_cfg)
    monkeypatch.setattr(cli, "_try_login", lambda: {"accountId": "ABC123"})
    rc = cli.cmd_doctor(cli.build_parser().parse_args(["doctor", "--login"]))
    out = capsys.readouterr().out
    assert rc == 0
    assert "Login OK" in out
    assert "ABC123" in out
    assert "abcd1234" not in out   # full key never printed
    assert "ab***" in out          # key shown redacted


def test_doctor_login_failure(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_config", _fake_cfg)

    def boom():
        raise RuntimeError("bad creds")

    monkeypatch.setattr(cli, "_try_login", boom)
    rc = cli.cmd_doctor(cli.build_parser().parse_args(["doctor", "--login"]))
    out = capsys.readouterr().out
    assert rc == 1
    assert "Login failed" in out


def test_doctor_offline_by_default(monkeypatch):
    monkeypatch.setattr(cli, "_load_config", _fake_cfg)
    called = {"login": False}
    monkeypatch.setattr(cli, "_try_login", lambda: called.__setitem__("login", True) or {})
    rc = cli.cmd_doctor(cli.build_parser().parse_args(["doctor"]))
    assert rc == 0
    assert called["login"] is False


def test_config_prints_redacted_view(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_config", lambda: _fake_cfg(cap_api_key="supersecretkey"))
    rc = cli.cmd_config(cli.build_parser().parse_args(["config"]))
    out = capsys.readouterr().out
    assert rc == 0
    assert "Effective configuration" in out
    assert "supersecretkey" not in out   # never print the full secret
    assert "su***" in out                # _redact: first 2 chars + ***
    assert "CAP_ALLOW_TRADING" in out
    assert "max_open_positions" in out


def test_config_missing_creds(monkeypatch, capsys):
    from capital_cli.core.errors import ConfigMissingError

    def boom():
        raise ConfigMissingError("Missing CAP_API_KEY")

    monkeypatch.setattr(cli, "_load_config", boom)
    rc = cli.cmd_config(cli.build_parser().parse_args(["config"]))
    out = capsys.readouterr().out
    assert rc == 1
    assert "init" in out


def test_config_source_detects_cmd(monkeypatch, capsys):
    monkeypatch.setenv("CAP_API_KEY_CMD", "echo k")
    monkeypatch.setattr(cli, "_load_config", _fake_cfg)
    rc = cli.cmd_config(cli.build_parser().parse_args(["config"]))
    out = capsys.readouterr().out
    assert rc == 0
    assert "secret-exec" in out
    assert "CAP_API_KEY_CMD" in out


def test_config_prints_preview_reuse(monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "_load_config", lambda: _fake_cfg(cap_preview_reuse=SimpleNamespace(value="block"))
    )
    assert cli.cmd_config(cli.build_parser().parse_args(["config"])) == 0
    out = capsys.readouterr().out
    assert "  CAP_PREVIEW_REUSE      = block" in out


def _real_config_env(monkeypatch, tmp_path):
    """Make _load_config build a fresh SDK Config from env only (no cached/global .env)."""
    import capital_cli.core.config as core_config

    monkeypatch.setattr(core_config, "_config", None)
    monkeypatch.setenv("CAP_ENV_FILE", str(tmp_path / "absent.env"))
    monkeypatch.setenv("CAP_API_KEY", "k")
    monkeypatch.setenv("CAP_IDENTIFIER", "i@example.com")
    monkeypatch.setenv("CAP_API_PASSWORD", "p")


def test_config_preview_reuse_from_env(monkeypatch, tmp_path, capsys):
    _real_config_env(monkeypatch, tmp_path)
    monkeypatch.delenv("CAP_PREVIEW_REUSE", raising=False)
    assert cli.cmd_config(cli.build_parser().parse_args(["config"])) == 0
    assert "CAP_PREVIEW_REUSE      = block" in capsys.readouterr().out
    monkeypatch.setattr("capital_cli.core.config._config", None)
    monkeypatch.setenv("CAP_PREVIEW_REUSE", "allow")
    assert cli.cmd_config(cli.build_parser().parse_args(["config"])) == 0
    assert "CAP_PREVIEW_REUSE      = allow" in capsys.readouterr().out


def test_config_rejects_invalid_preview_reuse(monkeypatch, tmp_path, capsys):
    _real_config_env(monkeypatch, tmp_path)
    monkeypatch.setenv("CAP_PREVIEW_REUSE", "sometimes")
    rc = cli.cmd_config(cli.build_parser().parse_args(["config"]))
    out = capsys.readouterr().out
    assert rc == 1
    assert "CAP_PREVIEW_REUSE" in out
    assert "Traceback" not in out


def test_doctor_shows_preview_reuse(monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "_load_config", lambda: _fake_cfg(cap_preview_reuse=SimpleNamespace(value="block"))
    )
    rc = cli.cmd_doctor(cli.build_parser().parse_args(["doctor"]))
    assert rc == 0
    out = capsys.readouterr().out
    assert "preview_reuse" in out
    assert "block" in out


# ---- setup ---------------------------------------------------------------


def _no_default_env(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", tmp_path / "absent" / ".env")


def test_setup_always_points_at_default_env_file(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    cli.main(["setup", "--client", "cursor"])
    out = capsys.readouterr().out
    default = str(tmp_path / "absent" / ".env")
    assert default in out
    assert f"this entry reads {default}; run `uvx capitalcom-mcp init` to create it." in out


def test_setup_missing_custom_env_file_names_init_path(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    custom = tmp_path / "mine" / ".env"
    cli.main(["setup", "--client", "cursor", "--env-file", str(custom)])
    out = capsys.readouterr().out
    assert f"run `uvx capitalcom-mcp init --path {custom}` to create it." in out


def test_setup_default_env_found_message(monkeypatch, tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text("x=1\n")
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", env)
    cli.main(["setup", "--client", "cursor"])
    assert f"this entry reads {env} (found)." in capsys.readouterr().out


def test_setup_relative_env_file_is_absolute(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    cli.main(["setup", "--client", "cursor", "--env-file", "rel/.env"])
    assert str(tmp_path.resolve() / "rel" / ".env") in capsys.readouterr().out


def test_setup_tilde_config_path_expanded(monkeypatch, tmp_path):
    _no_default_env(monkeypatch, tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    rc = cli.main(["setup", "--client", "cursor", "--write", "--config-path", "~/m.json"])
    assert rc == 0
    assert (tmp_path / "m.json").is_file()


def test_setup_vscode_mentions_workspace(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    cli.main(["setup", "--client", "vscode"])
    out = capsys.readouterr().out
    assert "workspace" in out
    assert "run this from your project folder" in out


def test_setup_existing_file_prints_only_entry(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    target = tmp_path / "mcp.json"
    target.write_text("{}")
    cli.main(["setup", "--client", "cursor", "--config-path", str(target)])
    out = capsys.readouterr().out
    assert "Merge the `capitalcom` entry into" in out
    assert '"capitalcom": {' in out
    assert "Create " not in out
    assert '\n"mcpServers": {\n' in out


def test_setup_win32_claude_code_quoting_note(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    monkeypatch.setattr(cli.sys, "platform", "win32")
    cli.main(["setup", "--client", "claude-code"])
    assert "POSIX shells and PowerShell" in capsys.readouterr().out


def test_init_hint_points_at_setup(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "_prompt", lambda label, default=None: default or "x")
    monkeypatch.setattr(cli, "_prompt_secret", lambda label: "s")
    cli.main(["init", "--path", str(tmp_path / ".env")])
    out = capsys.readouterr().out
    assert "capitalcom-mcp setup --client" in out
    assert '"args": ["capitalcom-mcp"]' not in out


@pytest.mark.parametrize("client", ["claude-desktop", "claude-code", "cursor", "vscode"])
def test_setup_prints_without_secrets(client, monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    rc = cli.main(["setup", "--client", client, "--config-path", str(tmp_path / "c.json")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "capitalcom-mcp==" in out
    assert "CAP_API_KEY" not in out
    assert "CAP_API_PASSWORD" not in out
    assert "capitalcom-mcp init" in out
    assert not (tmp_path / "c.json").exists()
    if client == "claude-code":
        assert "claude mcp add-json capitalcom" in out
    elif client == "vscode":
        assert '"servers"' in out
    else:
        assert '"mcpServers"' in out


def test_setup_no_pin_and_env_file(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    cli.main(["setup", "--client", "cursor", "--no-pin", "--env-file", "/e/.env"])
    out = capsys.readouterr().out
    assert '"capitalcom-mcp"' in out
    assert "CAP_ENV_FILE" in out
    assert "/e/.env" in out


def test_setup_default_env_never_leaks_content(monkeypatch, tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text("CAP_API_KEY=secret-value\n")
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", env)
    cli.main(["setup", "--client", "cursor"])
    out = capsys.readouterr().out
    assert str(env) in out
    assert "secret-value" not in out


def test_setup_write_creates_and_reports_backup(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    target = tmp_path / "mcp.json"
    args = ["setup", "--client", "cursor", "--write", "--config-path", str(target)]
    assert cli.main(args) == 0
    assert "capitalcom" in json.loads(target.read_text())["mcpServers"]
    capsys.readouterr()
    target.write_text('{"mcpServers": {"other": {"command": "x"}}}')
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "Backup" in out and ".bak-" in out
    assert len(list(tmp_path.glob("mcp.json.bak-*"))) == 1


def test_setup_write_claude_code_exits_2(capsys):
    rc = cli.main(["setup", "--client", "claude-code", "--write"])
    assert rc == 2
    assert "command" in capsys.readouterr().err


def test_setup_unknown_client_lists_names(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "--client", "emacs"])
    assert exc.value.code != 0
    err = capsys.readouterr().err
    for name in ("claude-desktop", "claude-code", "cursor", "vscode"):
        assert name in err


def test_setup_refusal_exits_1_and_keeps_file(monkeypatch, tmp_path, capsys):
    _no_default_env(monkeypatch, tmp_path)
    target = tmp_path / "mcp.json"
    target.write_text("{ not json")
    rc = cli.main(["setup", "--client", "cursor", "--write", "--config-path", str(target)])
    assert rc == 1
    assert "not plain valid JSON" in capsys.readouterr().err
    assert target.read_text() == "{ not json"
    assert [p.name for p in tmp_path.iterdir()] == ["mcp.json"]


@pytest.mark.parametrize("client", ["cursor", "vscode"])
def test_setup_link_prints_link_for_envless_entry(client, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", tmp_path / "missing.env")
    rc = cli.main(["setup", "--client", client, "--link"])
    out = capsys.readouterr().out
    assert rc == 0
    from capital_mcp import __version__, client_setup

    entry = client_setup.server_entry(client, version=__version__)
    link = next(
        line for line in out.splitlines() if line.startswith(("cursor://", "https://vscode.dev"))
    )
    decoded = client_setup.decode_link(link)
    assert decoded == (entry if client == "cursor" else {"name": "capitalcom", **entry})
    assert "--write --force" not in out
    assert "credentials are read from the `init` file by default" in out
    assert "uvx capitalcom-mcp init" in out


@pytest.mark.parametrize("client", ["claude-desktop", "claude-code"])
def test_setup_link_rejected_for_other_clients(client, capsys):
    rc = cli.main(["setup", "--client", client, "--link"])
    assert rc == 2
    assert "--link" in capsys.readouterr().err


# ---- default credentials file ---------------------------------------------


def _write_fake_env(path):
    cli.write_env_file(path, env="demo", api_key="kk-key", identifier="id@example.com", api_password="pw-x")


def _fresh_sdk_config(monkeypatch):
    from capital_cli.core import config as core_config

    monkeypatch.setattr(core_config, "_config", None)
    for k in ("CAP_API_KEY", "CAP_IDENTIFIER", "CAP_API_PASSWORD", "CAP_API_KEY_CMD",
              "CAP_IDENTIFIER_CMD", "CAP_API_PASSWORD_CMD"):
        monkeypatch.delenv(k, raising=False)


def test_default_env_applied_when_nothing_else_set(monkeypatch, tmp_path):
    default = tmp_path / "cfg" / ".env"
    _write_fake_env(default)
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", default)
    monkeypatch.chdir(tmp_path)
    cli._apply_default_env_file()
    assert os.environ["CAP_ENV_FILE"] == str(default)


def test_default_env_not_set_when_file_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", tmp_path / "nope.env")
    monkeypatch.chdir(tmp_path)
    cli._apply_default_env_file()
    assert "CAP_ENV_FILE" not in os.environ


def test_explicit_cap_env_file_wins(monkeypatch, tmp_path):
    default = tmp_path / "default.env"
    _write_fake_env(default)
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", default)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CAP_ENV_FILE", "/explicit/.env")
    cli._apply_default_env_file()
    assert os.environ["CAP_ENV_FILE"] == "/explicit/.env"


def test_empty_file_in_cap_env_file_is_left_alone(monkeypatch, tmp_path):
    """The MCPB bundle sets CAP_ENV_FILE to an empty file; the init file must not replace it."""
    default = tmp_path / "default.env"
    _write_fake_env(default)
    empty = tmp_path / "empty.env"
    empty.write_text("")
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", default)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CAP_ENV_FILE", str(empty))
    cli._apply_default_env_file()
    assert os.environ["CAP_ENV_FILE"] == str(empty)


def test_local_dotenv_wins_over_default(monkeypatch, tmp_path):
    default = tmp_path / "default.env"
    _write_fake_env(default)
    work = tmp_path / "work"
    work.mkdir()
    (work / ".env").write_text("CAP_ENV=demo\n")
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", default)
    monkeypatch.chdir(work)
    cli._apply_default_env_file()
    assert "CAP_ENV_FILE" not in os.environ


@pytest.mark.parametrize("argv", [["doctor"], ["config"]])
def test_doctor_and_config_find_the_init_file(argv, monkeypatch, tmp_path, capsys):
    default = tmp_path / "cfg" / ".env"
    _write_fake_env(default)
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", default)
    monkeypatch.chdir(tmp_path)
    _fresh_sdk_config(monkeypatch)
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "kk-key" not in out and "pw-x" not in out


def test_doctor_login_applies_default_env(monkeypatch, tmp_path):
    default = tmp_path / ".env.init"
    _write_fake_env(default)
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", default)
    monkeypatch.chdir(tmp_path)
    _fresh_sdk_config(monkeypatch)
    seen = {}
    monkeypatch.setattr(cli, "_try_login", lambda: seen.setdefault("env", os.environ.get("CAP_ENV_FILE")) and {})
    assert cli.main(["doctor", "--login"]) == 0
    assert seen["env"] == str(default)


def test_run_applies_the_same_resolution(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_apply_default_env_file", lambda: calls.append(1))
    import capital_mcp.server as server

    monkeypatch.setattr(server.mcp, "run", lambda **k: None)
    cli.main(["run", "--transport", "stdio"])
    assert calls == [1]


def test_version_flag(capsys):
    from capital_mcp import __version__

    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"capitalcom-mcp {__version__}"


def test_setup_write_prints_credentials_line(monkeypatch, tmp_path, capsys):
    env = tmp_path / "init.env"
    env.write_text("x=1\n")
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", env)
    target = tmp_path / "mcp.json"
    assert cli.main(["setup", "--client", "cursor", "--write", "--config-path", str(target)]) == 0
    assert f"this entry reads {env} (found)." in capsys.readouterr().out
    target.unlink()
    monkeypatch.setattr(cli, "DEFAULT_ENV_PATH", tmp_path / "missing.env")
    assert cli.main(["setup", "--client", "cursor", "--write", "--config-path", str(target)]) == 0
    assert "run `uvx capitalcom-mcp init` to create it." in capsys.readouterr().out


def test_vscode_link_hint_names_user_profile(capsys):
    cli.main(["setup", "--client", "vscode", "--link"])
    out = capsys.readouterr().out
    assert "VS Code user profile" in out
    assert "credentials are read from the `init` file by default" in out
