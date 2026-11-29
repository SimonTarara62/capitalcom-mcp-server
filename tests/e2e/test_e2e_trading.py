"""E2E (opt-in): preview + trade-mutation MCP tools against the demo API.

Mutation tests place REAL demo orders and REQUIRE the demo .env to enable trading
for the target EPIC (CAP_ALLOW_TRADING=true + CAP_ALLOWED_EPICS). They fail with
a clear message if it isn't enabled, and always clean up (close/cancel) what they
open. Run on a DEMO account only.
"""

import asyncio
import json
import os
import sys

import pytest

pytestmark = pytest.mark.e2e

if not os.environ.get("CAP_MCP_E2E"):
    pytest.skip("set CAP_MCP_E2E=1 to run e2e", allow_module_level=True)

# Use a 24/7 market so executions run regardless of the hour (GOLD etc. close
# outside exchange hours, which would reject market-order execution).
EPIC = "BTCUSD"
SIZE = 0.01


async def _call(client, name, args=None):
    result = await client.call_tool(name, args or {})
    return result.data


def _trading_enabled_for(epic: str) -> bool:
    import capital_mcp.context as ctx

    policy = ctx.get_app().risk_policy
    if not policy.allow_trading:
        return False
    allowed = [e.upper() for e in policy.allowed_epics]
    return "ALL" in allowed or epic.upper() in allowed


def _assert_account_marker(data):
    assert data["account"]["environment"] == "demo"
    assert data["account"]["account_id"]


async def test_e2e_preview_position(mcp_client):
    data = await _call(
        mcp_client,
        "cap_trade_preview_position",
        {"epic": EPIC, "direction": "BUY", "size": SIZE},
    )
    assert data["preview_id"]
    assert isinstance(data["all_checks_passed"], bool)
    _assert_account_marker(data)


async def test_e2e_preview_working_order(mcp_client):
    market = await _call(mcp_client, "cap_market_get", {"epic": EPIC})
    bid = market["snapshot"]["bid"]
    data = await _call(
        mcp_client,
        "cap_trade_preview_working_order",
        {"epic": EPIC, "direction": "BUY", "type": "LIMIT", "level": bid * 0.5, "size": SIZE},
    )
    assert data["preview_id"]
    _assert_account_marker(data)


async def test_e2e_preferences_set(mcp_client):
    assert _trading_enabled_for(EPIC), (
        "Full e2e places real DEMO orders: set CAP_ALLOW_TRADING=true and add "
        f"{EPIC} (or ALL) to CAP_ALLOWED_EPICS in the demo .env."
    )
    current = await _call(mcp_client, "cap_account_preferences_get")
    hedging = bool(current.get("hedgingMode", False))
    data = await _call(
        mcp_client,
        "cap_account_preferences_set",
        {"hedging_mode": hedging, "confirm": True},
    )
    assert isinstance(data, dict)


async def test_e2e_execute_close_position(mcp_client):
    assert _trading_enabled_for(EPIC), (
        "Full e2e places real DEMO orders: set CAP_ALLOW_TRADING=true and add "
        f"{EPIC} (or ALL) to CAP_ALLOWED_EPICS in the demo .env."
    )
    preview = await _call(
        mcp_client,
        "cap_trade_preview_position",
        {"epic": EPIC, "direction": "BUY", "size": SIZE},
    )
    assert preview["all_checks_passed"], preview["checks"]
    executed = await _call(
        mcp_client,
        "cap_trade_execute_position",
        {"preview_id": preview["preview_id"], "confirm": True, "wait_for_confirm": True},
    )
    deal_ref = executed.get("dealReference")
    assert deal_ref
    _assert_account_marker(executed)
    confirm = await _call(
        mcp_client, "cap_trade_confirm_wait", {"deal_reference": deal_ref, "timeout_s": 15.0}
    )
    assert confirm.get("status") in {"ACCEPTED", "REJECTED", "TIMEOUT"}
    positions = (await _call(mcp_client, "cap_trade_positions_list")).get("positions", [])
    deal_id = next(
        (
            p.get("position", {}).get("dealId")
            for p in positions
            if p.get("market", {}).get("epic") == EPIC
        ),
        None,
    )
    assert deal_id, "could not resolve the opened position's dealId"
    try:
        market = await _call(mcp_client, "cap_market_get", {"epic": EPIC})
        # A stop below a BUY. The broker caps how far a stop may sit from the price
        # (seen: about 5% on BTCUSD, "error.invalid.stoploss.minvalue"), and the cap
        # varies, so stay well inside it: 2% below the bid.
        stop_level = round(market["snapshot"]["bid"] * 0.98, 1)
        amended = await _call(
            mcp_client,
            "cap_trade_positions_amend",
            {"deal_id": deal_id, "stop_level": stop_level, "confirm": True},
        )
        assert isinstance(amended, dict)
    finally:
        closed = await _call(
            mcp_client, "cap_trade_positions_close", {"deal_id": deal_id, "confirm": True}
        )
        assert isinstance(closed, dict)


async def test_e2e_execute_cancel_order(mcp_client):
    assert _trading_enabled_for(EPIC), (
        "Full e2e places real DEMO orders: set CAP_ALLOW_TRADING=true and add "
        f"{EPIC} (or ALL) to CAP_ALLOWED_EPICS in the demo .env."
    )
    market = await _call(mcp_client, "cap_market_get", {"epic": EPIC})
    bid = market["snapshot"]["bid"]
    level = round(bid * 0.5, 2)
    preview = await _call(
        mcp_client,
        "cap_trade_preview_working_order",
        {"epic": EPIC, "direction": "BUY", "type": "LIMIT", "level": level, "size": SIZE},
    )
    assert preview["all_checks_passed"], preview["checks"]
    executed = await _call(
        mcp_client,
        "cap_trade_execute_working_order",
        {"preview_id": preview["preview_id"], "confirm": True, "wait_for_confirm": True},
    )
    assert executed.get("dealReference")
    _assert_account_marker(executed)
    orders = (await _call(mcp_client, "cap_trade_orders_list")).get("workingOrders", [])
    deal_id = next(
        (
            o["workingOrderData"]["dealId"]
            for o in orders
            if o.get("marketData", {}).get("epic") == EPIC
        ),
        None,
    )
    assert deal_id, "could not resolve the working order's dealId"
    try:
        amended = await _call(
            mcp_client,
            "cap_trade_orders_amend",
            {"deal_id": deal_id, "level": round(bid * 0.55, 2), "confirm": True},
        )
        assert isinstance(amended, dict)
    finally:
        cancelled = await _call(
            mcp_client, "cap_trade_orders_cancel", {"deal_id": deal_id, "confirm": True}
        )
        assert isinstance(cancelled, dict)


async def _assert_preview_reuse_blocked(client):
    contents = await client.read_resource("cap://risk-policy")
    policy = json.loads(contents[0].text)
    assert policy.get("preview_reuse") == "block", (
        "this proof needs CAP_PREVIEW_REUSE=block (the default) in the demo env; "
        f"cap://risk-policy reports {policy.get('preview_reuse')!r}"
    )
    return policy


async def _second_execute_error(client, tool, preview_id, *, cap_reached=False):
    """Execute the same preview a second time and return the refusal text."""
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await client.call_tool(
            tool, {"preview_id": preview_id, "confirm": True, "wait_for_confirm": True}
        )
    text = str(exc.value)
    # RISK_LIMIT is acceptable only when the position cap was already full after
    # the first execute (the SDK checks the cap before it claims the preview).
    assert "PREVIEW_ALREADY_USED" in text or (cap_reached and "RISK_LIMIT" in text), text
    return text


async def _cleanup_new(list_new, close_one, what):
    """Close/cancel everything the test opened; never mask an in-flight error.

    Each close is isolated, the listing is retried once after a short wait (a
    just-accepted order may not be visible yet), and anything left over is
    reported (raised only when no other error is already propagating).
    """
    in_flight = sys.exc_info()[0] is not None
    problems = []
    for attempt in range(2):
        try:
            new = await list_new()
        except Exception as exc:  # noqa: BLE001 - collect, keep cleaning
            problems.append(f"listing {what} failed: {exc!r}")
            new = []
        for item in new:
            try:
                await close_one(item)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"closing {what} failed: {exc!r}")
        if attempt == 0:
            await asyncio.sleep(2)
    try:
        left = await list_new()
    except Exception as exc:  # noqa: BLE001
        left = []
        problems.append(f"final listing of {what} failed: {exc!r}")
    if left:
        problems.append(f"{len(left)} {what} left open on the demo account: {left}")
    if problems:
        message = "demo cleanup problems: " + "; ".join(problems)
        if in_flight:
            print(message)
        else:
            pytest.fail(message)


async def test_e2e_execute_position_twice_is_refused(mcp_client):
    assert _trading_enabled_for(EPIC), (
        "Full e2e places real DEMO orders: set CAP_ALLOW_TRADING=true and add "
        f"{EPIC} (or ALL) to CAP_ALLOWED_EPICS in the demo .env."
    )
    policy = await _assert_preview_reuse_blocked(mcp_client)

    async def _positions():
        return (await _call(mcp_client, "cap_trade_positions_list")).get("positions", [])

    before_ids = {p.get("position", {}).get("dealId") for p in await _positions()}

    async def _new():
        return [p for p in await _positions() if p.get("position", {}).get("dealId") not in before_ids]

    async def _close(p):
        await _call(
            mcp_client,
            "cap_trade_positions_close",
            {"deal_id": p["position"]["dealId"], "confirm": True},
        )

    preview = await _call(
        mcp_client,
        "cap_trade_preview_position",
        {"epic": EPIC, "direction": "BUY", "size": SIZE},
    )
    assert preview["all_checks_passed"], preview["checks"]
    try:
        executed = await _call(
            mcp_client,
            "cap_trade_execute_position",
            {"preview_id": preview["preview_id"], "confirm": True, "wait_for_confirm": True},
        )
        deal_ref = executed.get("dealReference")
        assert deal_ref
        _assert_account_marker(executed)
        max_open = policy.get("max_open_positions")
        # len(...) counts the positions that existed before the test plus ours.
        cap_reached = max_open is not None and len(await _positions()) >= max_open
        text = await _second_execute_error(
            mcp_client, "cap_trade_execute_position", preview["preview_id"], cap_reached=cap_reached
        )
        if "PREVIEW_ALREADY_USED" in text:
            assert deal_ref in text
        new = await _new()
        assert len(new) == 1, f"expected exactly one new position, got {len(new)}"
    finally:
        await _cleanup_new(_new, _close, "positions")


async def test_e2e_execute_working_order_twice_is_refused(mcp_client):
    assert _trading_enabled_for(EPIC), (
        "Full e2e places real DEMO orders: set CAP_ALLOW_TRADING=true and add "
        f"{EPIC} (or ALL) to CAP_ALLOWED_EPICS in the demo .env."
    )
    await _assert_preview_reuse_blocked(mcp_client)

    async def _orders():
        return (await _call(mcp_client, "cap_trade_orders_list")).get("workingOrders", [])

    before_ids = {o["workingOrderData"]["dealId"] for o in await _orders()}

    async def _new():
        return [o for o in await _orders() if o["workingOrderData"]["dealId"] not in before_ids]

    async def _cancel(o):
        await _call(
            mcp_client,
            "cap_trade_orders_cancel",
            {"deal_id": o["workingOrderData"]["dealId"], "confirm": True},
        )

    market = await _call(mcp_client, "cap_market_get", {"epic": EPIC})
    level = round(market["snapshot"]["bid"] * 0.5, 2)
    preview = await _call(
        mcp_client,
        "cap_trade_preview_working_order",
        {"epic": EPIC, "direction": "BUY", "type": "LIMIT", "level": level, "size": SIZE},
    )
    assert preview["all_checks_passed"], preview["checks"]
    try:
        executed = await _call(
            mcp_client,
            "cap_trade_execute_working_order",
            {"preview_id": preview["preview_id"], "confirm": True, "wait_for_confirm": True},
        )
        deal_ref = executed.get("dealReference")
        assert deal_ref
        _assert_account_marker(executed)
        text = await _second_execute_error(
            mcp_client, "cap_trade_execute_working_order", preview["preview_id"]
        )
        assert "PREVIEW_ALREADY_USED" in text and deal_ref in text, text
        new = await _new()
        assert len(new) == 1, f"expected exactly one new working order, got {len(new)}"
    finally:
        await _cleanup_new(_new, _cancel, "working orders")
