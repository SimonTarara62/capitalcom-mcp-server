import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "gen_wiki", Path(__file__).resolve().parents[1] / "scripts" / "gen_wiki.py"
)
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def _run(tmp_path, monkeypatch):
    monkeypatch.setattr(gen, "WIKI", tmp_path)
    gen.main()
    return tmp_path


def test_generator_writes_all_reference_pages(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch)
    assert {p.name for p in out.glob("*.md")} == {
        "Tools-Reference.md", "Resources-Reference.md", "Prompts-Reference.md",
        "Configuration-Reference.md", "Error-Reference.md",
    }


def test_tools_page_lists_all_42(tmp_path, monkeypatch):
    md = (_run(tmp_path, monkeypatch) / "Tools-Reference.md").read_text(encoding="utf-8")
    assert md.startswith(gen.BANNER)
    for name in ("cap_session_status", "cap_market_prices", "cap_trade_preview_position",
                 "cap_watchlists_create", "cap_stream_prices", "search", "fetch"):
        assert f"`{name}`" in md
    assert md.count("### `") == 42


def test_config_page_has_env_vars(tmp_path, monkeypatch):
    md = (_run(tmp_path, monkeypatch) / "Configuration-Reference.md").read_text(encoding="utf-8")
    assert "`CAP_API_KEY`" in md
    assert "`CAP_ALLOW_TRADING`" in md


def test_config_page_shows_each_limit_default_per_environment(tmp_path, monkeypatch):
    md = (_run(tmp_path, monkeypatch) / "Configuration-Reference.md").read_text(encoding="utf-8")
    rows = {ln.split("|")[1].strip(): ln.split("|")[3].strip() for ln in md.splitlines() if ln.startswith("| `CAP_")}
    assert rows["`CAP_MAX_ORDERS_PER_DAY`"] == "live `20`, demo `200`"
    assert rows["`CAP_MAX_OPEN_POSITIONS`"] == "live `3`, demo `10`"
    assert rows["`CAP_MAX_POSITION_SIZE`"] == "live `1.0`, demo `100000.0`"
    assert rows["`CAP_MAX_WORKING_ORDER_SIZE`"] == "live `1.0`, demo `100000.0`"
    assert md.count("Reserved") == 1  # the SDK's own note on CAP_PING_INTERVAL_S, once


def test_config_page_lists_every_frozen_setting(tmp_path, monkeypatch):
    import json

    from capital_mcp.settings_names import all_setting_names

    md = (_run(tmp_path, monkeypatch) / "Configuration-Reference.md").read_text(encoding="utf-8")
    snapshot = json.loads((Path(__file__).parent / "snapshots" / "settings.json").read_text())
    for name in sorted(set(snapshot) | set(all_setting_names())):
        assert f"| `{name}` |" in md, f"{name} missing from the Configuration Reference"


def test_error_page_lists_safety_errors(tmp_path, monkeypatch):
    md = (_run(tmp_path, monkeypatch) / "Error-Reference.md").read_text(encoding="utf-8")
    for e in ("TradingDisabledError", "EpicNotAllowedError", "DryRunError",
              "ConfirmRequiredError", "RiskLimitError"):
        assert f"`{e}`" in md


def test_tools_page_shows_title_and_marker(tmp_path, monkeypatch):
    md = (_run(tmp_path, monkeypatch) / "Tools-Reference.md").read_text(encoding="utf-8")

    def section(name):
        return md.split(f"### `{name}`")[1].split("### `")[0]

    assert "Changes state (destructive)" in section("cap_trade_execute_position")
    assert "**Execute previewed position**" in section("cap_trade_execute_position")
    assert "Read-only" in section("cap_market_get")
    assert "Changes state" in section("cap_watchlists_create")
    assert "destructive" not in section("cap_watchlists_create")


def test_type_name_is_stable_across_python_versions():
    # Python 3.14 gives unions the name "Union"; the page must not depend on that.
    import typing

    assert gen._type_name(str | None) == "str | None"
    assert gen._type_name(typing.Optional[int]) == "int | None"  # noqa: UP045
    assert gen._type_name(bool) == "bool"


def test_error_page_has_meaning_for_every_sdk_code(tmp_path, monkeypatch):
    from capital_cli.core import errors as errmod

    md = (_run(tmp_path, monkeypatch) / "Error-Reference.md").read_text(encoding="utf-8")
    assert "| Code | Meaning |" in md
    codes = [v for k, v in vars(errmod.ErrorCode).items() if k.isupper()]
    for code in codes:
        rows = [ln for ln in md.splitlines() if ln.startswith(f"| `{code}` |")]
        assert len(rows) == 1, code
        meaning = rows[0].split("|")[2].strip()
        assert meaning, code
