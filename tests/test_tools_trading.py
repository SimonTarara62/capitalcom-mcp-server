from datetime import UTC, datetime

import pytest

import capital_mcp.server as server

pytestmark = pytest.mark.asyncio


async def test_positions_list(client, fake_app):
    fake_app.trading.list_positions.return_value = {"positions": []}
    result = await client.call_tool("cap_trade_positions_list", {})
    fake_app.trading.list_positions.assert_awaited_once()
    assert result.data == {"positions": []}


async def test_confirm_get_calls_module_fn(client, fake_app, monkeypatch):
    from unittest.mock import AsyncMock
    fn = AsyncMock(return_value={"status": "ACCEPTED"})
    monkeypatch.setattr(server, "get_confirmation", fn)
    result = await client.call_tool("cap_trade_confirm_get", {"deal_reference": "o_123"})
    fn.assert_awaited_once_with("o_123")
    assert result.data == {"status": "ACCEPTED"}


async def test_confirm_wait_passes_args(client, fake_app, monkeypatch):
    from unittest.mock import AsyncMock
    fn = AsyncMock(return_value={"status": "ACCEPTED"})
    monkeypatch.setattr(server, "wait_for_confirmation", fn)
    await client.call_tool(
        "cap_trade_confirm_wait",
        {"deal_reference": "o_123", "timeout_s": 5.0, "poll_interval_ms": 250},
    )
    fn.assert_awaited_once_with("o_123", timeout_s=5.0, poll_interval_ms=250)


async def test_preview_position_builds_request_and_serializes(client, fake_app):
    from types import SimpleNamespace

    captured = {}

    async def fake_preview(req):
        captured["req"] = req
        return SimpleNamespace(
            preview_id="pv-1",
            normalized_request={"epic": "GOLD"},
            checks=[SimpleNamespace(model_dump=lambda: {"check": "size", "passed": True, "message": "ok"})],
            all_checks_passed=True,
            estimated_entry=2000.0,
            estimated_risk_notes=None,
            created_at=datetime.now(UTC),
        )

    fake_app.trading.preview_position = fake_preview
    result = await client.call_tool(
        "cap_trade_preview_position",
        {"epic": "GOLD", "direction": "buy", "size": 0.5, "stop_distance": 15},
    )
    assert result.data["preview_id"] == "pv-1"
    assert result.data["all_checks_passed"] is True
    assert 0 < result.data["expires_in_seconds"] <= 120
    assert str(captured["req"].direction).upper().endswith("BUY")
    assert captured["req"].size == 0.5


async def test_execute_position_maps_wait_flag(client, fake_app):
    fake_app.trading.execute_position.return_value = {"dealReference": "o_1"}
    await client.call_tool(
        "cap_trade_execute_position",
        {"preview_id": "pv-1", "confirm": True, "wait_for_confirm": False, "timeout_s": 5.0},
    )
    fake_app.trading.execute_position.assert_awaited_once_with(
        "pv-1", confirm=True, wait=False, timeout_s=5.0
    )


async def test_close_position_maps_args(client, fake_app):
    fake_app.trading.close_position.return_value = {"dealReference": "o_2"}
    await client.call_tool("cap_trade_positions_close", {"deal_id": "d1", "confirm": True})
    fake_app.trading.close_position.assert_awaited_once_with(
        "d1", confirm=True, wait=True, timeout_s=15.0
    )


async def test_cancel_order_maps_args(client, fake_app):
    fake_app.trading.cancel_order.return_value = {"dealReference": "o_3"}
    await client.call_tool("cap_trade_orders_cancel", {"deal_id": "o1", "confirm": True})
    fake_app.trading.cancel_order.assert_awaited_once_with(
        "o1", confirm=True, wait=True, timeout_s=15.0
    )


async def test_amend_position_builds_body(client, fake_app):
    fake_app.trading.amend_position.return_value = {"dealReference": "o_4"}
    await client.call_tool(
        "cap_trade_positions_amend",
        {"deal_id": "d1", "stop_level": 1990.0, "profit_level": 2100.0, "confirm": True},
    )
    fake_app.trading.amend_position.assert_awaited_once_with(
        "d1",
        body={"stopLevel": 1990.0, "profitLevel": 2100.0},
        confirm=True,
        wait=True,
        timeout_s=15.0,
    )


async def test_amend_order_builds_body(client, fake_app):
    fake_app.trading.amend_order.return_value = {"dealReference": "o_5"}
    await client.call_tool(
        "cap_trade_orders_amend",
        {"deal_id": "o1", "level": 2050.0, "good_till_date": "2026-12-31T00:00:00", "confirm": True},
    )
    fake_app.trading.amend_order.assert_awaited_once_with(
        "o1",
        body={"level": 2050.0, "goodTillDate": "2026-12-31T00:00:00"},
        confirm=True,
        wait=True,
        timeout_s=15.0,
    )


def _already_used_error():
    from capital_cli.core.errors import ErrorCode, PreviewError

    return PreviewError(
        "Preview pv-1 was already executed (deal reference o_123). "
        "Create a new preview to trade again.",
        code=ErrorCode.PREVIEW_ALREADY_USED,
    )


async def test_execute_position_surfaces_preview_already_used(client, fake_app):
    from fastmcp.exceptions import ToolError

    fake_app.trading.execute_position.side_effect = _already_used_error()
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "pv-1", "confirm": True})
    assert "PREVIEW_ALREADY_USED" in str(exc.value)
    assert "o_123" in str(exc.value)


async def test_execute_working_order_surfaces_preview_already_used(client, fake_app):
    from fastmcp.exceptions import ToolError

    fake_app.trading.execute_working_order.side_effect = _already_used_error()
    with pytest.raises(ToolError) as exc:
        await client.call_tool(
            "cap_trade_execute_working_order", {"preview_id": "pv-1", "confirm": True}
        )
    assert "PREVIEW_ALREADY_USED" in str(exc.value)
    assert "o_123" in str(exc.value)


async def test_non_sdk_error_gets_no_code_prefix(client, fake_app):
    from fastmcp.exceptions import ToolError

    fake_app.trading.execute_position.side_effect = RuntimeError("boom")
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "pv-1", "confirm": True})
    text = str(exc.value)
    assert "boom" in text
    assert "PREVIEW_" not in text
    assert "RISK_LIMIT" not in text


async def test_other_sdk_error_code_is_prefixed(client, fake_app):
    from capital_cli.core.errors import ErrorCode, PreviewError
    from fastmcp.exceptions import ToolError

    fake_app.trading.execute_position.side_effect = PreviewError(
        "Preview pv-1 has expired.", code=ErrorCode.PREVIEW_EXPIRED
    )
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "pv-1", "confirm": True})
    assert str(exc.value).startswith("PREVIEW_EXPIRED:")


_MARKER = {"environment": "demo", "account_id": "TEST123"}


def _preview_stub():
    from types import SimpleNamespace

    async def fake_preview(req):
        return SimpleNamespace(
            preview_id="pv-1",
            normalized_request={},
            checks=[],
            all_checks_passed=True,
            estimated_entry=1.0,
            estimated_risk_notes=None,
            created_at=datetime.now(UTC),
        )

    return fake_preview


async def _call_marked(client, fake_app, tool):
    if tool == "cap_trade_preview_position":
        fake_app.trading.preview_position = _preview_stub()
        args = {"epic": "GOLD", "direction": "buy", "size": 1}
    elif tool == "cap_trade_preview_working_order":
        fake_app.trading.preview_working_order = _preview_stub()
        args = {"epic": "GOLD", "direction": "buy", "type": "LIMIT", "level": 1.0, "size": 1}
    elif tool == "cap_trade_execute_position":
        fake_app.trading.execute_position.return_value = {"dealReference": "o_1"}
        args = {"preview_id": "pv-1", "confirm": True}
    else:
        fake_app.trading.execute_working_order.return_value = {"dealReference": "o_2"}
        args = {"preview_id": "pv-1", "confirm": True}
    return (await client.call_tool(tool, args)).data


_MARKED_TOOLS = [
    "cap_trade_preview_position",
    "cap_trade_preview_working_order",
    "cap_trade_execute_position",
    "cap_trade_execute_working_order",
]


@pytest.mark.parametrize("tool", _MARKED_TOOLS)
async def test_trade_tools_carry_account_marker(client, fake_app, tool):
    data = await _call_marked(client, fake_app, tool)
    assert data["account"] == _MARKER


@pytest.mark.parametrize("tool", _MARKED_TOOLS)
async def test_account_marker_is_read_at_call_time(client, fake_app, tool):
    fake_app.session.get_status.return_value.account_id = "OTHER9"
    data = await _call_marked(client, fake_app, tool)
    assert data["account"] == {"environment": "demo", "account_id": "OTHER9"}


@pytest.mark.parametrize("tool", ["cap_trade_execute_position", "cap_trade_execute_working_order"])
async def test_execute_with_colliding_account_key_still_succeeds(client, fake_app, tool):
    method = getattr(fake_app.trading, tool.removeprefix("cap_trade_"))
    method.return_value = {"dealReference": "o_9", "account": "x"}
    result = await client.call_tool(tool, {"preview_id": "pv-1", "confirm": True})
    assert result.data["account"] == "x"
    assert result.data["dealReference"] == "o_9"
    assert result.data["account_marker"] == _MARKER


@pytest.mark.parametrize("tool", _MARKED_TOOLS)
async def test_account_marker_with_unknown_account_id_is_none(client, fake_app, tool):
    fake_app.session.get_status.return_value.account_id = None
    data = await _call_marked(client, fake_app, tool)
    assert data["account"] == {"environment": "demo", "account_id": None}


async def test_confirm_required_message_names_the_tool_parameter(client, fake_app):
    from capital_cli.core.errors import ConfirmRequiredError
    from fastmcp.exceptions import ToolError

    fake_app.trading.execute_position.side_effect = ConfirmRequiredError()
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "pv-1", "confirm": True})
    text = str(exc.value)
    assert text.startswith("CONFIRM_REQUIRED: ")
    assert "confirm=true" in text
    assert "--yes" not in text


async def test_preview_expiry_follows_configured_ttl(client, fake_app):
    fake_app.config.cap_preview_cache_ttl_s = 45
    fake_app.trading.preview_position = _preview_stub()
    data = (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "GOLD", "direction": "buy", "size": 1}
        )
    ).data
    assert 0 < data["expires_in_seconds"] <= 45


async def test_preview_expiry_counts_down_from_creation(client, fake_app):
    from datetime import timedelta

    stub = _preview_stub()

    async def aged(req):
        p = await stub(req)
        p.created_at = datetime.now(UTC) - timedelta(seconds=100)
        return p

    fake_app.trading.preview_position = aged
    data = (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "GOLD", "direction": "buy", "size": 1}
        )
    ).data
    assert 0 < data["expires_in_seconds"] <= 20


@pytest.mark.parametrize(
    ("tool", "service"),
    [("cap_trade_positions_amend", "amend_position"), ("cap_trade_orders_amend", "amend_order")],
)
async def test_amend_with_nothing_to_change_is_refused(client, fake_app, tool, service):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError, match=r"^INVALID_REQUEST: "):
        await client.call_tool(tool, {"deal_id": "d1", "confirm": True})
    fake_app.session.ensure_logged_in.assert_not_awaited()
    getattr(fake_app.trading, service).assert_not_awaited()


@pytest.mark.parametrize("flag", ["trailing_stop", "guaranteed_stop"])
async def test_amend_position_sends_false_flag(client, fake_app, flag):
    fake_app.trading.amend_position.return_value = {"dealReference": "o_4"}
    await client.call_tool(
        "cap_trade_positions_amend", {"deal_id": "d1", flag: False, "confirm": True}
    )
    key = "trailingStop" if flag == "trailing_stop" else "guaranteedStop"
    fake_app.trading.amend_position.assert_awaited_once_with(
        "d1", body={key: False}, confirm=True, wait=True, timeout_s=15.0
    )


async def test_preview_without_created_at_reports_zero(client, fake_app):
    stub = _preview_stub()

    async def bare(req):
        p = await stub(req)
        del p.created_at
        return p

    fake_app.trading.preview_position = bare
    data = (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "GOLD", "direction": "buy", "size": 1}
        )
    ).data
    assert data["expires_in_seconds"] == 0
