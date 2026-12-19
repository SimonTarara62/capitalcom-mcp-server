"""Shared helpers for the e2e tests (demo account only).

House rules: a test closes or cancels only what IT opened (diff against the ids
present before it started), and never touches anything else on the account.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import pytest


async def call(client, name, args=None):
    result = await client.call_tool(name, args or {})
    return result.data


async def stream_until_all_tick(
    client, epics: list[str], *, attempts: int = 3, duration_s: float = 10.0
) -> dict[str, Any]:
    """The first cap_stream_prices result that holds a tick of every EPIC.

    One stream must show them all: that proves one subscription delivers several
    markets. The demo feed is sometimes quiet for one market for several seconds,
    so a stream that misses one is repeated, `attempts` streams at most; then the
    test fails and says what each stream saw (the markets among the returned
    ticks, and how many ticks the stream kept). Streams that missed a market
    are printed when a later one passes, so a market that often goes missing
    stays visible in the log. A stream that did not complete fails the test at
    once, without another stream.

    The tool returns the last 100 ticks. It is asked to keep one tick per market
    and second, so a busy market cannot push the other one out of them.
    """
    args = {"epics": epics, "duration_s": duration_s, "update_interval_s": 1.0}
    missed: list[tuple[list[str], int]] = []
    for _ in range(attempts):
        data = await call(client, "cap_stream_prices", args)
        assert data.get("status") == "completed", data
        seen = {tick["epic"] for tick in data.get("ticks", [])}
        if set(epics) <= seen:
            if missed:
                print(f"streams without a tick of every market before this one: {missed}")
            return data
        missed.append((sorted(seen), data.get("ticks_received", 0)))
    raise AssertionError(
        f"expected ticks for {sorted(epics)} in one stream; {attempts} streams of "
        f"{duration_s} s saw {missed}"
    )


async def read_policy(client) -> dict[str, Any]:
    contents = await client.read_resource("cap://risk-policy")
    return json.loads(contents[0].text)


def trading_enabled_for(epic: str) -> bool:
    import capital_mcp.context as ctx

    policy = ctx.get_app().risk_policy
    if not policy.allow_trading:
        return False
    allowed = [e.upper() for e in policy.allowed_epics]
    return "ALL" in allowed or epic.upper() in allowed


def require_trading(epic: str) -> None:
    assert trading_enabled_for(epic), (
        "Full e2e places real DEMO orders: set CAP_ALLOW_TRADING=true and add "
        f"{epic} (or ALL) to CAP_ALLOWED_EPICS in the demo .env."
    )


async def market_facts(client, epic: str) -> dict[str, Any]:
    """Broker minimum / maximum size, status and prices of one market.

    The dealing rules sit at the top level or under ``instrument``; both are read.
    """
    market = await call(client, "cap_market_get", {"epic": epic})
    rules = market.get("dealingRules") or market.get("instrument", {}).get("dealingRules") or {}
    snapshot = market.get("snapshot", {})
    facts = {
        "min_size": (rules.get("minDealSize") or {}).get("value"),
        "max_size": (rules.get("maxDealSize") or {}).get("value"),
        "status": snapshot.get("marketStatus"),
        "bid": snapshot.get("bid"),
        "offer": snapshot.get("offer"),
    }
    assert facts["min_size"], f"{epic}: no minimum deal size in the market details: {rules}"
    assert facts["bid"] and facts["offer"], f"{epic}: no bid/offer in the snapshot: {snapshot}"
    return facts


async def positions(client) -> list[dict[str, Any]]:
    return (await call(client, "cap_trade_positions_list")).get("positions", [])


async def position_ids(client) -> set[str]:
    return {p.get("position", {}).get("dealId") for p in await positions(client)}


async def orders(client) -> list[dict[str, Any]]:
    return (await call(client, "cap_trade_orders_list")).get("workingOrders", [])


async def order_ids(client) -> set[str]:
    return {o["workingOrderData"]["dealId"] for o in await orders(client)}


def new_positions_lister(client, before_ids):
    async def _new():
        return [
            p
            for p in await positions(client)
            if p.get("position", {}).get("dealId") not in before_ids
        ]

    return _new


def new_orders_lister(client, before_ids):
    async def _new():
        return [
            o for o in await orders(client) if o["workingOrderData"]["dealId"] not in before_ids
        ]

    return _new


def position_closer(client):
    async def _close(p):
        await call(
            client,
            "cap_trade_positions_close",
            {"deal_id": p["position"]["dealId"], "confirm": True},
        )

    return _close


def order_canceller(client):
    async def _cancel(o):
        await call(
            client,
            "cap_trade_orders_cancel",
            {"deal_id": o["workingOrderData"]["dealId"], "confirm": True},
        )

    return _cancel


async def open_position(client, epic, size, **levels) -> dict[str, Any]:
    """Preview and execute a BUY market order; return the execute result.

    The caller wraps this in try/finally with a diff-based clean-up, so a failure
    half way still closes whatever did open.
    """
    preview = await call(
        client,
        "cap_trade_preview_position",
        {"epic": epic, "direction": "BUY", "size": size, **levels},
    )
    assert preview["all_checks_passed"], f"preview of {epic} {size} failed: {preview['checks']}"
    executed = await call(
        client,
        "cap_trade_execute_position",
        {"preview_id": preview["preview_id"], "confirm": True, "wait_for_confirm": True},
    )
    assert executed.get("dealReference"), executed
    return executed


async def cleanup_new(list_new, close_one, what):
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
