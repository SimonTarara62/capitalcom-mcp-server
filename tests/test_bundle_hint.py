"""Messages that name a setting tell a bundle user which form field to change.

The marker variable CAPITALCOM_MCP_BUNDLE=1 is set by mcpb/server.py. On a live
environment a message about a limit also says that the account is real money,
with or without the bundle.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from capital_mcp.shaping import BUNDLE_MARKER, setting_hint

SIZE = "Size 2.0 exceeds the limit of 1.0 set by CAP_MAX_POSITION_SIZE."
DAILY = (
    "Daily order limit reached (20/20 today, resets at 00:00 UTC). "
    "The limit is set by CAP_MAX_ORDERS_PER_DAY."
)
OPEN = "Open position limit reached (3/3). Close a position or raise CAP_MAX_OPEN_POSITIONS."
STREAM = "WebSocket streaming is disabled. Set CAP_WS_ENABLED=true to enable."
FORM = "In the Claude Desktop extension, change \"{}\" in the extension's settings."
REAL = "This is a real-money account."


@pytest.mark.parametrize(
    ("message", "title"),
    [
        (SIZE, "Max order size"),
        ("Size 2 exceeds the limit of 1 set by CAP_MAX_WORKING_ORDER_SIZE.", "Max order size"),
        (DAILY, "Max orders per day"),
        (OPEN, "Max open positions"),
        (STREAM, "Live streaming"),
    ],
)
def test_bundle_on_demo_names_the_form_field(message, title):
    assert setting_hint(message, in_bundle=True, live=False) == f"{message} {FORM.format(title)}"


@pytest.mark.parametrize(
    ("message", "title"),
    [(SIZE, "Max order size"), (DAILY, "Max orders per day"), (OPEN, "Max open positions")],
)
def test_bundle_on_live_adds_real_money_for_limits(message, title):
    assert setting_hint(message, in_bundle=True, live=True) == (
        f"{message} {FORM.format(title)} {REAL}"
    )


def test_bundle_on_live_streaming_is_not_a_money_limit():
    assert setting_hint(STREAM, in_bundle=True, live=True) == f"{STREAM} {FORM.format('Live streaming')}"


@pytest.mark.parametrize("message", [SIZE, DAILY, OPEN, STREAM])
def test_outside_the_bundle_on_demo_nothing_is_added(message):
    assert setting_hint(message, in_bundle=False, live=False) == message


@pytest.mark.parametrize("message", [SIZE, DAILY, OPEN])
def test_outside_the_bundle_on_live_a_limit_message_says_real_money(message):
    assert setting_hint(message, in_bundle=False, live=True) == f"{message} {REAL}"


def test_outside_the_bundle_on_live_streaming_is_unchanged():
    assert setting_hint(STREAM, in_bundle=False, live=True) == STREAM


def test_message_without_a_setting_is_unchanged():
    for in_bundle in (True, False):
        for live in (True, False):
            assert setting_hint("Preview p1 not found.", in_bundle=in_bundle, live=live) == (
                "Preview p1 not found."
            )


def test_two_settings_give_one_sentence_naming_both_fields_once():
    message = f"Preview p did not pass its checks: daily_order_limit: {DAILY} size: {SIZE}"
    assert setting_hint(message, in_bundle=True, live=False) == (
        f"{message} In the Claude Desktop extension, change \"Max orders per day\" and "
        "\"Max order size\" in the extension's settings."
    )


def test_both_size_settings_name_the_one_field_once():
    message = "CAP_MAX_POSITION_SIZE and CAP_MAX_WORKING_ORDER_SIZE"
    assert setting_hint(message, in_bundle=True, live=False) == f"{message}. {FORM.format('Max order size')}"


def test_a_longer_name_containing_a_setting_does_not_match():
    assert setting_hint("CAP_MAX_POSITION_SIZE_X", in_bundle=True, live=True) == (
        "CAP_MAX_POSITION_SIZE_X"
    )


# ---- wired into the tools -------------------------------------------------


@pytest.fixture(params=[(False, "demo"), (False, "live"), (True, "demo"), (True, "live")],
                ids=["plain-demo", "plain-live", "bundle-demo", "bundle-live"])  # fmt: skip
def mode(request, monkeypatch, fake_app):
    in_bundle, env = request.param
    if in_bundle:
        monkeypatch.setenv(BUNDLE_MARKER, "1")
    else:
        monkeypatch.delenv(BUNDLE_MARKER, raising=False)
    fake_app.config.cap_env = SimpleNamespace(value=env)
    return in_bundle, env == "live"


async def test_tool_error_naming_a_limit_gets_the_hint(client, fake_app, mode):
    from capital_cli.core.errors import RiskLimitError
    from fastmcp.exceptions import ToolError

    fake_app.trading.execute_position.side_effect = RiskLimitError(OPEN)
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "p", "confirm": True})
    assert str(exc.value) == f"RISK_LIMIT: {setting_hint(OPEN, in_bundle=mode[0], live=mode[1])}"


async def test_failed_preview_check_gets_the_hint_and_passed_ones_do_not(client, fake_app, mode):
    passed = "Size 0.5 within limit 1.0"

    async def preview(req):
        return SimpleNamespace(
            preview_id="pv", normalized_request={}, all_checks_passed=False,
            estimated_entry=None, estimated_risk_notes=None, created_at=datetime.now(UTC),
            suggested_size=None,
            checks=[
                SimpleNamespace(model_dump=lambda: {"check": "daily_order_limit", "passed": False, "message": DAILY}),
                SimpleNamespace(model_dump=lambda: {"check": "max_position_size", "passed": True, "message": passed + " CAP_MAX_POSITION_SIZE"}),
            ],
        )  # fmt: skip

    fake_app.trading.preview_position = preview
    data = (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "GOLD", "direction": "BUY", "size": 1}
        )
    ).data
    assert data["checks"][0]["message"] == setting_hint(DAILY, in_bundle=mode[0], live=mode[1])
    assert data["checks"][1]["message"] == passed + " CAP_MAX_POSITION_SIZE"


async def test_stream_error_data_gets_the_hint(client, fake_app, mode):
    from capital_cli.core.errors import ErrorCode, SessionError

    def failing(*a, **kw):
        async def gen():
            raise SessionError(STREAM, code=ErrorCode.STREAMING_DISABLED)
            yield  # pragma: no cover

        return gen()

    fake_app.stream.prices = failing
    data = (await client.call_tool("cap_stream_prices", {"epics": ["GOLD"], "duration_s": 1})).data
    assert data["code"] == "STREAMING_DISABLED"
    assert data["message"] == setting_hint(STREAM, in_bundle=mode[0], live=mode[1])


# ---- only the server's own text decides; joined as a sentence ---------------


def test_the_sentence_follows_a_full_stop_and_one_space():
    hinted = setting_hint("Limit set by CAP_MAX_ORDERS_PER_DAY", in_bundle=True, live=False)
    assert hinted == f"Limit set by CAP_MAX_ORDERS_PER_DAY. {FORM.format('Max orders per day')}"
    hinted = setting_hint(f"{DAILY}  ", in_bundle=True, live=False)
    assert hinted == f"{DAILY} {FORM.format('Max orders per day')}"


def test_names_are_looked_for_only_in_the_scanned_text():
    message = "Epic 'CAP_MAX_ORDERS_PER_DAY' is not allowed."
    assert setting_hint(message, in_bundle=True, live=True, scan="") == message
    assert setting_hint("x.", in_bundle=True, live=False, scan=DAILY) == (
        f"x. {FORM.format('Max orders per day')}"
    )


_ODD_EPIC = "Epic 'CAP_MAX_ORDERS_PER_DAY' is not allowed. Allowed: GOLD"


def _check(name, passed, message):
    return SimpleNamespace(model_dump=lambda: {"check": name, "passed": passed, "message": message})


async def test_failed_epic_allowed_check_names_allowed_epics_by_rule(client, fake_app, monkeypatch):
    monkeypatch.setenv(BUNDLE_MARKER, "1")
    fake_app.config.cap_env = SimpleNamespace(value="live")

    async def preview(req):
        return SimpleNamespace(
            preview_id="pv", normalized_request={}, all_checks_passed=False,
            estimated_entry=None, estimated_risk_notes=None, created_at=datetime.now(UTC),
            suggested_size=None, checks=[_check("epic_allowed", False, _ODD_EPIC)],
        )  # fmt: skip

    fake_app.trading.preview_position = preview
    data = (
        await client.call_tool(
            "cap_trade_preview_position",
            {"epic": "CAP_MAX_ORDERS_PER_DAY", "direction": "BUY", "size": 1},
        )
    ).data
    # The hint follows the check (Allowed EPICs), never the setting named in the caller's EPIC.
    assert data["checks"][0]["message"] == f"{_ODD_EPIC}. {FORM.format('Allowed EPICs')} {REAL}"


def _failed_preview_error(failed):
    from capital_cli.core.errors import ErrorCode, PreviewError

    listing = "; ".join(f"{f['check']}: {f['message'].removesuffix('.')}" for f in failed)
    return PreviewError(
        f"Preview pv did not pass its checks and cannot be executed: {listing}. "
        "Fix the cause and create a new preview.",
        code=ErrorCode.PREVIEW_CHECKS_FAILED,
        details={"failed_checks": failed},
    )


async def _execute_error(client, fake_app, exc) -> str:
    from fastmcp.exceptions import ToolError

    fake_app.trading.execute_position.side_effect = exc
    with pytest.raises(ToolError) as info:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "pv", "confirm": True})
    return str(info.value)


@pytest.fixture
def bundle_demo(monkeypatch, fake_app):
    monkeypatch.setenv(BUNDLE_MARKER, "1")
    fake_app.config.cap_env = SimpleNamespace(value="demo")


async def test_executing_a_preview_failed_on_its_epic_names_allowed_epics(client, fake_app, bundle_demo):
    exc = _failed_preview_error([{"check": "epic_allowed", "message": _ODD_EPIC}])
    text = await _execute_error(client, fake_app, exc)
    assert text == f"PREVIEW_CHECKS_FAILED: {exc.message} {FORM.format('Allowed EPICs')}"
    assert "Max orders per day" not in text


async def test_executing_a_preview_failed_on_the_daily_limit_gets_one_hint(
    client, fake_app, bundle_demo
):
    exc = _failed_preview_error([
        {"check": "epic_allowed", "message": _ODD_EPIC},
        {"check": "daily_order_limit", "message": DAILY},
    ])  # fmt: skip
    text = await _execute_error(client, fake_app, exc)
    assert text == (
        f"PREVIEW_CHECKS_FAILED: {exc.message} In the Claude Desktop extension, change "
        "\"Allowed EPICs\" and \"Max orders per day\" in the extension's settings."
    )
    assert text.count("In the Claude Desktop extension") == 1


@pytest.mark.parametrize("code", ["UPSTREAM_ERROR", "INVALID_REQUEST"])
async def test_errors_echoing_outside_text_get_no_hint(client, fake_app, bundle_demo, code):
    from capital_cli.core.errors import CapitalCLIError

    message = "HTTP 400: error.invalid.epic CAP_MAX_ORDERS_PER_DAY"
    text = await _execute_error(client, fake_app, CapitalCLIError(code, message))
    assert text == f"{code}: {message}"


async def test_stream_upstream_error_naming_a_setting_gets_no_hint(client, fake_app, bundle_demo):
    from capital_cli.core.errors import CapitalCLIError, ErrorCode

    message = "WebSocket closed: CAP_WS_ENABLED"

    def failing(*a, **kw):
        async def gen():
            raise CapitalCLIError(ErrorCode.UPSTREAM_ERROR, message)
            yield  # pragma: no cover

        return gen()

    fake_app.stream.prices = failing
    data = (await client.call_tool("cap_stream_prices", {"epics": ["GOLD"], "duration_s": 1})).data
    assert data["message"] == message


# ---- trading gates, the allowlist, the account pin and an invalid configuration ----------

TRADING_OFF = "Trading is disabled. Set CAP_ALLOW_TRADING=true to enable."
TRADING_CHECK = "Trading is disabled (CAP_ALLOW_TRADING=false)"
EMPTY_EPICS = (
    "Invalid configuration: Value error, CAP_ALLOW_TRADING is true but CAP_ALLOWED_EPICS is "
    "empty. Specify allowed EPICs (or 'ALL' for unrestricted)."
)


def _expected(message, mode, titles, money):
    in_bundle, live = mode
    extra = []
    if in_bundle:
        extra.append(
            "In the Claude Desktop extension, change "
            + " and ".join(f'"{t}"' for t in titles)
            + " in the extension's settings."
        )
    if live and money:
        extra.append(REAL)
    if not extra:
        return message
    text = message if message.endswith(".") else message + "."
    return " ".join([text, *extra])


async def test_trading_disabled_names_allow_trading(client, fake_app, mode):
    from capital_cli.core.errors import TradingDisabledError

    text = await _execute_error(client, fake_app, TradingDisabledError())
    assert text == f"TRADING_DISABLED: {_expected(TRADING_OFF, mode, ['Allow trading'], True)}"


async def test_failed_trading_enabled_check_names_allow_trading(client, fake_app, mode):
    async def preview(req):
        return SimpleNamespace(
            preview_id="pv", normalized_request={}, all_checks_passed=False,
            estimated_entry=None, estimated_risk_notes=None, created_at=datetime.now(UTC),
            suggested_size=None, checks=[_check("trading_enabled", False, TRADING_CHECK)],
        )  # fmt: skip

    fake_app.trading.preview_position = preview
    data = (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "GOLD", "direction": "BUY", "size": 1}
        )
    ).data
    assert data["checks"][0]["message"] == _expected(TRADING_CHECK, mode, ["Allow trading"], True)


async def test_failed_epic_allowed_check_names_allowed_epics(client, fake_app, mode):
    message = "Epic 'ETHUSD' not in allowlist"

    async def preview(req):
        return SimpleNamespace(
            preview_id="pv", normalized_request={}, all_checks_passed=False,
            estimated_entry=None, estimated_risk_notes=None, created_at=datetime.now(UTC),
            suggested_size=None, checks=[_check("epic_allowed", False, message)],
        )  # fmt: skip

    fake_app.trading.preview_position = preview
    data = (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "ETHUSD", "direction": "BUY", "size": 1}
        )
    ).data
    assert data["checks"][0]["message"] == _expected(message, mode, ["Allowed EPICs"], True)


async def test_epic_not_allowed_names_allowed_epics(client, fake_app, mode):
    from capital_cli.core.errors import CapitalCLIError, ErrorCode

    message = "Epic 'CAP_MAX_ORDERS_PER_DAY' is not allowed"  # caller text never decides
    text = await _execute_error(client, fake_app, CapitalCLIError(ErrorCode.EPIC_NOT_ALLOWED, message))
    assert text == f"EPIC_NOT_ALLOWED: {_expected(message, mode, ['Allowed EPICs'], True)}"


async def test_config_invalid_naming_settings_names_the_fields(client, fake_app, mode):
    from capital_cli.core.errors import ConfigError

    text = await _execute_error(client, fake_app, ConfigError(EMPTY_EPICS))
    assert text == (
        f"CONFIG_INVALID: {_expected(EMPTY_EPICS, mode, ['Allow trading', 'Allowed EPICs'], True)}"
    )


async def test_pinned_account_refusal_names_default_account_id(client, fake_app, mode):
    from fastmcp.exceptions import ToolError

    fake_app.session.config = SimpleNamespace(cap_default_account_id="PIN1")
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_session_switch_account", {"account_id": "OTHER"})
    message = (
        "this server is pinned to account PIN1 by CAP_DEFAULT_ACCOUNT_ID; switching to OTHER "
        "would be undone by the next call. Change or unset CAP_DEFAULT_ACCOUNT_ID to use "
        "another account."
    )
    # The account pin is not a money limit: no real-money sentence, even on live.
    assert str(exc.value) == f"INVALID_REQUEST: {_expected(message, mode, ['Default account ID'], False)}"


async def test_pinned_account_hint_ignores_a_setting_named_in_the_requested_id(
    client, fake_app, bundle_demo
):
    from fastmcp.exceptions import ToolError

    fake_app.session.config = SimpleNamespace(cap_default_account_id="PIN1")
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_session_switch_account", {"account_id": "CAP_MAX_ORDERS_PER_DAY"})
    assert "Max orders per day" not in str(exc.value)
    assert FORM.format("Default account ID") in str(exc.value)


@pytest.mark.parametrize(("env", "money"), [(None, False), ("demo", False), (" Demo ", False),
                                            ("live", True), ("LIVE", True)])  # fmt: skip
async def test_app_that_cannot_be_built_reads_the_environment_from_cap_env(
    client, monkeypatch, env, money
):
    """CONFIG_INVALID while building the app: a demo user is not told it is real money."""
    from capital_cli.core.errors import ConfigError
    from fastmcp.exceptions import ToolError

    from capital_mcp import server

    def broken():
        raise ConfigError(EMPTY_EPICS)

    monkeypatch.setattr(server, "get_app", broken)
    monkeypatch.setenv(BUNDLE_MARKER, "1")
    if env is None:
        monkeypatch.delenv("CAP_ENV", raising=False)
    else:
        monkeypatch.setenv("CAP_ENV", env)
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "p", "confirm": True})
    expected = _expected(EMPTY_EPICS, (True, money), ["Allow trading", "Allowed EPICs"], True)
    assert str(exc.value) == f"CONFIG_INVALID: {expected}"
