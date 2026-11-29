"""E2E (opt-in): preview + trade-mutation MCP tools against the demo API.

Mutation tests place REAL demo orders and REQUIRE the demo .env to enable trading
for the target EPIC (CAP_ALLOW_TRADING=true + CAP_ALLOWED_EPICS). They fail with
a clear message if it isn't enabled, and always clean up (close/cancel) what they
open. Run on a DEMO account only.
"""

import json
import os

import pytest

from tests.e2e import helpers
from tests.e2e.helpers import cleanup_new as _cleanup_new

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


# ---- 0.9.0 proofs: working orders on FX, amend, failed previews, deal ids ----

FX_EPIC = "EURUSD"


async def test_e2e_fx_working_order_minimum_size(mcp_client):
    """A far-from-market EURUSD limit order at the broker minimum is accepted on any day.

    A working order passes the market_open check even when FX is closed, so this
    does not depend on the hour.
    """
    helpers.require_trading(FX_EPIC)
    facts = await helpers.market_facts(mcp_client, FX_EPIC)
    size = facts["min_size"]
    before_ids = await helpers.order_ids(mcp_client)
    try:
        level = round(facts["bid"] * 0.8, 5)
        preview = await _call(
            mcp_client,
            "cap_trade_preview_working_order",
            {"epic": FX_EPIC, "direction": "BUY", "type": "LIMIT", "level": level, "size": size},
        )
        assert preview["all_checks_passed"], (
            f"expected EURUSD working order {size} @ {level} (market status "
            f"{facts['status']}) to pass; checks: {preview['checks']}"
        )
        executed = await _call(
            mcp_client,
            "cap_trade_execute_working_order",
            {"preview_id": preview["preview_id"], "confirm": True, "wait_for_confirm": True},
        )
        assert executed.get("dealReference"), executed
        confirmation = executed.get("confirmation") or {}
        assert confirmation.get("dealStatus") == "ACCEPTED", (
            f"expected the working order to be ACCEPTED, got {confirmation}"
        )
        assert "position_deal_id" not in executed, executed
        new = await helpers.new_orders_lister(mcp_client, before_ids)()
        assert len(new) == 1, f"expected exactly one new working order, got {new}"
        assert new[0]["marketData"]["epic"] == FX_EPIC
    finally:
        await _cleanup_new(
            helpers.new_orders_lister(mcp_client, before_ids),
            helpers.order_canceller(mcp_client),
            "working orders",
        )


async def _position_levels(client, deal_id):
    got = await _call(client, "cap_trade_positions_get", {"deal_id": deal_id})
    position = got["position"]
    return position.get("stopLevel"), position.get("profitLevel")


async def test_e2e_amend_keeps_take_profit(mcp_client):
    """Amending only the stop leaves the take-profit; remove_profit removes just that."""
    helpers.require_trading(EPIC)
    facts = await helpers.market_facts(mcp_client, EPIC)
    before_ids = await helpers.position_ids(mcp_client)
    try:
        # Both levels stay within about 2% of the price: the broker rejects distant stops.
        stop = round(facts["bid"] * 0.98, 1)
        profit = round(facts["offer"] * 1.02, 1)
        executed = await helpers.open_position(
            mcp_client, EPIC, facts["min_size"], stop_level=stop, profit_level=profit
        )
        deal_id = executed.get("position_deal_id")
        assert deal_id, f"no position_deal_id after opening a position: {executed}"
        stop_0, profit_0 = await _position_levels(mcp_client, deal_id)
        assert stop_0 is not None and profit_0 is not None, (
            f"expected a stop and a take-profit after opening, got stop={stop_0} profit={profit_0}"
        )

        new_stop = round(facts["bid"] * 0.985, 1)
        await _call(
            mcp_client,
            "cap_trade_positions_amend",
            {"deal_id": deal_id, "stop_level": new_stop, "confirm": True},
        )
        stop_1, profit_1 = await _position_levels(mcp_client, deal_id)
        assert stop_1 == pytest.approx(new_stop, abs=0.2), (
            f"expected the stop at {new_stop}, read back {stop_1}"
        )
        assert profit_1 == profit_0, (
            f"amending only the stop changed the take-profit: {profit_0} -> {profit_1}"
        )

        await _call(
            mcp_client,
            "cap_trade_positions_amend",
            {"deal_id": deal_id, "remove_profit": True, "confirm": True},
        )
        stop_2, profit_2 = await _position_levels(mcp_client, deal_id)
        assert profit_2 is None, f"expected the take-profit removed, read back {profit_2}"
        assert stop_2 == stop_1, f"remove_profit changed the stop: {stop_1} -> {stop_2}"
    finally:
        await _cleanup_new(
            helpers.new_positions_lister(mcp_client, before_ids),
            helpers.position_closer(mcp_client),
            "positions",
        )


async def test_e2e_failed_preview_execute_lists_checks(mcp_client):
    """Executing a preview that failed a check is refused and the refusal names the check.

    Picks a closed market when one exists (a position preview there fails
    market_open); otherwise a size above the broker maximum (fails size).
    """
    from fastmcp.exceptions import ToolError

    helpers.require_trading(EPIC)
    before_positions = await helpers.position_ids(mcp_client)
    before_orders = await helpers.order_ids(mcp_client)
    orders_before = (await helpers.read_policy(mcp_client))["orders_today"]
    request = None
    expected = None
    for epic in (FX_EPIC, "GOLD"):
        if not helpers.trading_enabled_for(epic):
            continue
        facts = await helpers.market_facts(mcp_client, epic)
        if facts["status"] != "TRADEABLE":
            request = {"epic": epic, "direction": "BUY", "size": facts["min_size"]}
            expected = "market_open"
            break
    if request is None:
        facts = await helpers.market_facts(mcp_client, EPIC)
        assert facts["max_size"], f"{EPIC}: no maximum deal size to exceed in the market details"
        request = {"epic": EPIC, "direction": "BUY", "size": facts["max_size"] * 2}
        expected = "size"
    try:
        preview = await _call(mcp_client, "cap_trade_preview_position", request)
        failed = [c["check"] for c in preview["checks"] if not c.get("passed", True)]
        assert preview["all_checks_passed"] is False and expected in failed, (
            f"expected the check {expected!r} to fail for {request}; checks: {preview['checks']}"
        )
        with pytest.raises(ToolError) as exc:
            await mcp_client.call_tool(
                "cap_trade_execute_position",
                {"preview_id": preview["preview_id"], "confirm": True, "wait_for_confirm": True},
            )
        text = str(exc.value)
        assert "PREVIEW_CHECKS_FAILED" in text, f"expected PREVIEW_CHECKS_FAILED, got: {text}"
        assert f"{expected}:" in text, f"expected the refusal to name {expected!r}, got: {text}"
        assert (await helpers.read_policy(mcp_client))["orders_today"] == orders_before, (
            "a refused execute must not count as an order"
        )
    finally:
        await _cleanup_new(
            helpers.new_positions_lister(mcp_client, before_positions),
            helpers.position_closer(mcp_client),
            "positions",
        )
        await _cleanup_new(
            helpers.new_orders_lister(mcp_client, before_orders),
            helpers.order_canceller(mcp_client),
            "working orders",
        )


async def test_e2e_position_deal_id_resolves(mcp_client):
    """The position_deal_id of an execute result is accepted by cap_trade_positions_get."""
    helpers.require_trading(EPIC)
    facts = await helpers.market_facts(mcp_client, EPIC)
    before_ids = await helpers.position_ids(mcp_client)
    try:
        executed = await helpers.open_position(mcp_client, EPIC, facts["min_size"])
        deal_id = executed.get("position_deal_id")
        assert deal_id, f"no position_deal_id after opening a position: {executed}"
        got = await _call(mcp_client, "cap_trade_positions_get", {"deal_id": deal_id})
        assert got["position"]["dealId"] == deal_id, (
            f"cap_trade_positions_get({deal_id}) returned another position: {got}"
        )
        assert got["market"]["epic"] == EPIC, got
    finally:
        await _cleanup_new(
            helpers.new_positions_lister(mcp_client, before_ids),
            helpers.position_closer(mcp_client),
            "positions",
        )
