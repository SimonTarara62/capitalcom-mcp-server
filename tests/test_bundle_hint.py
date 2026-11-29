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


async def test_failed_epic_allowed_check_naming_a_setting_gets_no_hint(client, fake_app, monkeypatch):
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
    assert data["checks"][0]["message"] == _ODD_EPIC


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


async def test_executing_a_preview_failed_on_its_epic_gets_no_hint(client, fake_app, bundle_demo):
    exc = _failed_preview_error([{"check": "epic_allowed", "message": _ODD_EPIC}])
    text = await _execute_error(client, fake_app, exc)
    assert text == f"PREVIEW_CHECKS_FAILED: {exc.message}"


async def test_executing_a_preview_failed_on_the_daily_limit_gets_one_hint(
    client, fake_app, bundle_demo
):
    exc = _failed_preview_error([
        {"check": "epic_allowed", "message": _ODD_EPIC},
        {"check": "daily_order_limit", "message": DAILY},
    ])  # fmt: skip
    text = await _execute_error(client, fake_app, exc)
    assert text == f"PREVIEW_CHECKS_FAILED: {exc.message} {FORM.format('Max orders per day')}"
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
