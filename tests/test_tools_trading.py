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
        remove_stop=False,
        remove_profit=False,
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
        remove_stop=False,
        remove_profit=False,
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
    elif tool == "cap_trade_execute_working_order":
        fake_app.trading.execute_working_order.return_value = {"dealReference": "o_2"}
        args = {"preview_id": "pv-1", "confirm": True}
    else:
        method, args = _MANAGE_CALLS[tool]
        getattr(fake_app.trading, method).return_value = {"dealReference": "o_7"}
    return (await client.call_tool(tool, args)).data


_MANAGE_CALLS = {
    "cap_trade_positions_close": ("close_position", {"deal_id": "d1", "confirm": True}),
    "cap_trade_orders_cancel": ("cancel_order", {"deal_id": "d1", "confirm": True}),
    "cap_trade_positions_amend": (
        "amend_position", {"deal_id": "d1", "stop_level": 1.0, "confirm": True}
    ),
    "cap_trade_orders_amend": ("amend_order", {"deal_id": "d1", "level": 1.0, "confirm": True}),
}
_MARKED_TOOLS = [
    "cap_trade_preview_position",
    "cap_trade_preview_working_order",
    "cap_trade_execute_position",
    "cap_trade_execute_working_order",
    *_MANAGE_CALLS,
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


_COLLISION_CALLS = {
    "cap_trade_execute_position": ("execute_position", {"preview_id": "pv-1", "confirm": True}),
    "cap_trade_execute_working_order": (
        "execute_working_order", {"preview_id": "pv-1", "confirm": True}
    ),
    **_MANAGE_CALLS,
}


@pytest.mark.parametrize("tool", list(_COLLISION_CALLS))
async def test_completed_action_with_colliding_account_key_still_succeeds(
    client, fake_app, tool
):
    method, args = _COLLISION_CALLS[tool]
    getattr(fake_app.trading, method).return_value = {"dealReference": "o_9", "account": "x"}
    result = await client.call_tool(tool, args)
    assert result.data["account"] == "x"
    assert result.data["dealReference"] == "o_9"
    assert result.data["account_marker"] == _MARKER


@pytest.mark.parametrize("tool", list(_COLLISION_CALLS))
@pytest.mark.parametrize("active", ["ACT1", None])
async def test_status_read_failure_never_turns_a_completed_action_into_an_error(
    client, fake_app, tool, active
):
    method, args = _COLLISION_CALLS[tool]
    sent = {"dealReference": "o_9"} | ({"active_account_id": active} if active else {})
    getattr(fake_app.trading, method).return_value = sent
    fake_app.session.get_status.side_effect = RuntimeError("status unavailable")
    result = await client.call_tool(tool, args)
    getattr(fake_app.trading, method).assert_awaited_once()
    assert result.data["dealReference"] == "o_9"
    assert result.data["account"] == {"environment": "demo", "account_id": active}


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
        "d1", body={key: False}, confirm=True, wait=True, timeout_s=15.0,
        remove_stop=False, remove_profit=False,
    )


_AMEND = [("cap_trade_positions_amend", "amend_position"), ("cap_trade_orders_amend", "amend_order")]


@pytest.mark.parametrize(("tool", "service"), _AMEND)
@pytest.mark.parametrize("flag", ["remove_stop", "remove_profit"])
async def test_amend_remove_flag_alone_is_a_change_and_reaches_the_sdk(
    client, fake_app, tool, service, flag
):
    getattr(fake_app.trading, service).return_value = {"dealReference": "o_8"}
    await client.call_tool(tool, {"deal_id": "d1", flag: True, "confirm": True})
    expected = {"remove_stop": False, "remove_profit": False, flag: True}
    getattr(fake_app.trading, service).assert_awaited_once_with(
        "d1", body={}, confirm=True, wait=True, timeout_s=15.0, **expected
    )


@pytest.mark.parametrize(("tool", "service"), _AMEND)
async def test_amend_remove_flags_false_are_not_a_change(client, fake_app, tool, service):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError, match=r"^INVALID_REQUEST: "):
        await client.call_tool(
            tool, {"deal_id": "d1", "remove_stop": False, "remove_profit": False, "confirm": True}
        )
    getattr(fake_app.trading, service).assert_not_awaited()


@pytest.mark.parametrize(("tool", "service"), _AMEND)
async def test_amend_result_passes_the_sent_request_through(client, fake_app, tool, service):
    sent = {"stopLevel": 1.0, "profitLevel": 3.0}
    getattr(fake_app.trading, service).return_value = {"dealReference": "o_8", "amend_request": sent}
    data = (await client.call_tool(tool, {"deal_id": "d1", "stop_level": 1.0, "confirm": True})).data
    assert data["amend_request"] == sent


@pytest.mark.parametrize(("tool", "service"), _AMEND)
async def test_amend_remove_with_a_new_value_is_refused_by_the_sdk(client, fake_app, tool, service):
    from capital_cli.core.errors import CapitalCLIError, ErrorCode
    from fastmcp.exceptions import ToolError

    message = "remove_stop cannot be combined with a new stop (stopLevel, stopDistance or stopAmount)."
    getattr(fake_app.trading, service).side_effect = CapitalCLIError(
        ErrorCode.INVALID_REQUEST, message
    )
    with pytest.raises(ToolError) as exc:
        await client.call_tool(
            tool, {"deal_id": "d1", "stop_level": 1.0, "remove_stop": True, "confirm": True}
        )
    assert str(exc.value) == f"INVALID_REQUEST: {message}"


@pytest.mark.parametrize("flag", ["guaranteed_stop", "trailing_stop"])
async def test_amend_position_remove_stop_with_a_stop_flag_is_refused_locally(client, fake_app, flag):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await client.call_tool(
            "cap_trade_positions_amend",
            {"deal_id": "d1", "remove_stop": True, flag: True, "confirm": True},
        )
    assert str(exc.value) == (
        "INVALID_REQUEST: remove_stop cannot be combined with guaranteed_stop or trailing_stop."
    )
    fake_app.session.ensure_logged_in.assert_not_awaited()
    fake_app.trading.amend_position.assert_not_awaited()


@pytest.mark.parametrize("flag", ["guaranteed_stop", "trailing_stop"])
async def test_amend_position_remove_stop_with_a_false_flag_is_sent(client, fake_app, flag):
    fake_app.trading.amend_position.return_value = {"dealReference": "o_8"}
    await client.call_tool(
        "cap_trade_positions_amend",
        {"deal_id": "d1", "remove_stop": True, flag: False, "confirm": True},
    )
    fake_app.trading.amend_position.assert_awaited_once()


@pytest.mark.parametrize("flag", ["guaranteed_stop", "trailing_stop"])
async def test_amend_order_has_no_stop_flags_so_remove_stop_with_one_is_refused(client, fake_app, flag):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError, match=r"^INVALID_REQUEST: "):
        await client.call_tool(
            "cap_trade_orders_amend",
            {"deal_id": "d1", "remove_stop": True, flag: True, "confirm": True},
        )
    fake_app.session.ensure_logged_in.assert_not_awaited()
    fake_app.trading.amend_order.assert_not_awaited()


def _preview_with(**fields):
    stub = _preview_stub()

    async def preview(req):
        p = await stub(req)
        for k, v in fields.items():
            setattr(p, k, v)
        return p

    return preview


@pytest.mark.parametrize("tool", ["cap_trade_preview_position", "cap_trade_preview_working_order"])
async def test_preview_passes_suggested_size_through_when_set(client, fake_app, tool):
    fake_app.trading.preview_position = _preview_with(suggested_size=0.5)
    fake_app.trading.preview_working_order = _preview_with(suggested_size=0.5)
    args = {"epic": "GOLD", "direction": "BUY", "size": 0.49}
    if tool == "cap_trade_preview_working_order":
        args |= {"type": "LIMIT", "level": 1.0}
    data = (await client.call_tool(tool, args)).data
    assert data["suggested_size"] == 0.5


async def test_preview_without_suggested_size_has_no_such_key(client, fake_app):
    fake_app.trading.preview_position = _preview_with(suggested_size=None)
    data = (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "GOLD", "direction": "BUY", "size": 1}
        )
    ).data
    assert "suggested_size" not in data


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


# ---- enums, one error shape, position id (0.9.0) ----


@pytest.mark.parametrize(
    ("tool", "args", "message"),
    [
        (
            "cap_trade_preview_position",
            {"epic": "GOLD", "direction": "LONG", "size": 1},
            "INVALID_REQUEST: direction must be BUY or SELL (got 'LONG').",
        ),
        (
            "cap_trade_preview_working_order",
            {"epic": "GOLD", "direction": "BUY", "type": "MARKET", "level": 1.0, "size": 1},
            "INVALID_REQUEST: type must be LIMIT or STOP (got 'MARKET').",
        ),
        (
            "cap_trade_preview_working_order",
            {"epic": "GOLD", "direction": "UP", "type": "LIMIT", "level": 1.0, "size": 1},
            "INVALID_REQUEST: direction must be BUY or SELL (got 'UP').",
        ),
    ],
)
async def test_bad_enum_value_is_refused_with_code_and_valid_values(
    client, fake_app, tool, args, message
):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await client.call_tool(tool, args)
    assert str(exc.value) == message
    fake_app.trading.preview_position.assert_not_awaited()


async def test_lower_case_enum_input_is_normalised(client, fake_app):
    captured = []

    async def fake_preview(req):
        captured.append(req)
        return await _preview_stub()(req)

    fake_app.trading.preview_working_order = fake_preview
    await client.call_tool(
        "cap_trade_preview_working_order",
        {"epic": "GOLD", "direction": "sell", "type": "stop", "level": 1.0, "size": 1},
    )
    assert captured[0].direction.value == "SELL"
    assert captured[0].type.value == "STOP"


async def test_direction_and_type_schemas_are_enums(client):
    tools = {t.name: t for t in await client.list_tools()}
    for name in ("cap_trade_preview_position", "cap_trade_preview_working_order"):
        assert tools[name].input_schema["properties"]["direction"]["enum"] == ["BUY", "SELL"]
    order = tools["cap_trade_preview_working_order"].input_schema["properties"]["type"]
    assert order["enum"] == ["LIMIT", "STOP"]


async def test_execute_position_reports_the_position_id_not_the_order_id(client, fake_app):
    fake_app.trading.execute_position.return_value = {
        "dealReference": "o_1",
        "confirmation": {
            "status": "ACCEPTED",
            "dealStatus": "ACCEPTED",
            "dealId": "ORDER-ID",
            "affectedDeals": [{"dealId": "POSITION-ID", "status": "OPENED"}],
        },
    }
    data = (
        await client.call_tool("cap_trade_execute_position", {"preview_id": "p", "confirm": True})
    ).data
    assert data["position_deal_id"] == "POSITION-ID"
    assert data["confirmation"]["dealId"] == "ORDER-ID"


@pytest.mark.parametrize(
    "result",
    [
        {"dealReference": "o_1"},  # wait_for_confirm=false
        {"dealReference": "o_1", "confirmation": {"status": "TIMEOUT", "message": "t"}},
        {"dealReference": "o_1", "confirmation": {"status": "ACCEPTED", "dealId": "ORDER-ID"}},
        {"dealReference": "o_1", "confirmation": {"status": "ACCEPTED", "affectedDeals": []}},
        # REJECTED with a listed deal
        {
            "dealReference": "o_1",
            "confirmation": {
                "status": "REJECTED", "dealStatus": "REJECTED",
                "affectedDeals": [{"dealId": "X", "status": "OPENED"}],
            },
        },
        # an opposite order that only closed an existing position
        {
            "dealReference": "o_1",
            "confirmation": {
                "status": "ACCEPTED", "dealStatus": "ACCEPTED",
                "affectedDeals": [{"dealId": "X", "status": "FULLY_CLOSED"}],
            },
        },
        # an affected deal without its own status: when unsure, omit
        {
            "dealReference": "o_1",
            "confirmation": {
                "status": "ACCEPTED", "dealStatus": "ACCEPTED",
                "affectedDeals": [{"dealId": "X"}],
            },
        },
    ],
)
async def test_execute_position_omits_position_id_without_a_confirmed_deal(
    client, fake_app, result
):
    fake_app.trading.execute_position.return_value = result
    data = (
        await client.call_tool("cap_trade_execute_position", {"preview_id": "p", "confirm": True})
    ).data
    assert "position_deal_id" not in data


async def test_position_id_is_the_opened_deal_after_a_partial_close(client, fake_app):
    fake_app.trading.execute_position.return_value = {
        "dealReference": "o_1",
        "confirmation": {
            "status": "ACCEPTED", "dealStatus": "ACCEPTED", "dealId": "ORDER-ID",
            "affectedDeals": [
                {"dealId": "X", "status": "PARTIALLY_CLOSED"},
                {"dealId": "Y", "status": "OPENED"},
            ],
        },
    }
    data = (
        await client.call_tool("cap_trade_execute_position", {"preview_id": "p", "confirm": True})
    ).data
    assert data["position_deal_id"] == "Y"


@pytest.mark.parametrize(
    ("tool", "args", "called", "other"),
    [
        ("cap_trade_preview_position", {"epic": "G", "direction": "LONG", "size": 1},
         "preview_position", "preview_working_order"),
        ("cap_trade_preview_working_order",
         {"epic": "G", "direction": "BUY", "type": "MARKET", "level": 1.0, "size": 1},
         "preview_working_order", "preview_position"),
        ("cap_trade_preview_working_order",
         {"epic": "G", "direction": "UP", "type": "LIMIT", "level": 1.0, "size": 1},
         "preview_working_order", "preview_position"),
    ],
)
async def test_bad_enum_calls_no_service_method(client, fake_app, tool, args, called, other):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError):
        await client.call_tool(tool, args)
    getattr(fake_app.trading, called).assert_not_awaited()
    getattr(fake_app.trading, other).assert_not_awaited()


async def test_bad_value_echo_is_as_sent_and_truncated(client):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "G", "direction": "long", "size": 1}
        )
    assert str(exc.value) == "INVALID_REQUEST: direction must be BUY or SELL (got 'long')."
    with pytest.raises(ToolError) as exc:
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "G", "direction": "x" * 200, "size": 1}
        )
    assert "x" * 200 not in str(exc.value)
    assert "…" in str(exc.value)
    assert len(str(exc.value)) < 120


async def test_validation_error_inside_a_tool_body_is_not_rewritten(client, fake_app):
    from fastmcp.exceptions import ToolError
    from pydantic import TypeAdapter, ValidationError

    def boom(*a, **kw):
        try:
            TypeAdapter(int).validate_python("x")
        except ValidationError as e:
            raise e

    fake_app.trading.close_position.side_effect = boom
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_positions_close", {"deal_id": "d", "confirm": True})
    assert not str(exc.value).startswith("INVALID_REQUEST")


@pytest.mark.parametrize("size", [0, -1, float("nan"), float("inf")])
@pytest.mark.parametrize("tool", ["cap_trade_preview_position", "cap_trade_preview_working_order"])
async def test_non_positive_or_non_finite_size_is_refused(client, fake_app, tool, size):
    from fastmcp.exceptions import ToolError

    args = {"epic": "G", "direction": "BUY", "size": size}
    if tool == "cap_trade_preview_working_order":
        args |= {"type": "LIMIT", "level": 1.0}
    with pytest.raises(ToolError) as exc:
        await client.call_tool(tool, args)
    assert str(exc.value) == "INVALID_REQUEST: size must be a positive number."
    fake_app.trading.preview_position.assert_not_awaited()
    fake_app.trading.preview_working_order.assert_not_awaited()
