"""E2E (opt-in): streaming MCP tools. REQUIRE CAP_WS_ENABLED=true (fail loudly otherwise)."""

import os

import pytest

from tests.e2e.helpers import cleanup_new as _cleanup_new

pytestmark = pytest.mark.e2e

if not os.environ.get("CAP_MCP_E2E"):
    pytest.skip("set CAP_MCP_E2E=1 to run e2e", allow_module_level=True)

EPIC = "GOLD"


async def _call(client, name, args=None):
    result = await client.call_tool(name, args or {})
    return result.data


def _ws_enabled() -> bool:
    import capital_mcp.context as ctx

    return bool(ctx.get_app().config.cap_ws_enabled)


async def test_e2e_stream_prices(mcp_client):
    assert _ws_enabled(), "Full e2e needs streaming: set CAP_WS_ENABLED=true in the demo .env."
    data = await _call(
        mcp_client,
        "cap_stream_prices",
        {"epics": [EPIC], "duration_s": 3.0, "update_interval_s": 0.0},
    )
    assert data["status"] == "completed"
    assert "ticks" in data


async def test_e2e_stream_candles(mcp_client):
    assert _ws_enabled(), "Full e2e needs streaming: set CAP_WS_ENABLED=true in the demo .env."
    data = await _call(
        mcp_client,
        "cap_stream_candles",
        {"epics": [EPIC], "resolutions": ["MINUTE"], "duration_s": 5.0, "update_interval_s": 0.0},
    )
    assert data["status"] == "completed"
    assert "bars" in data


async def test_e2e_stream_alerts(mcp_client):
    assert _ws_enabled(), "Full e2e needs streaming: set CAP_WS_ENABLED=true in the demo .env."
    market = await _call(mcp_client, "cap_market_get", {"epic": EPIC})
    bid = market["snapshot"]["bid"]
    data = await _call(
        mcp_client,
        "cap_stream_alerts",
        {
            "alerts": {EPIC: {"level": bid * 0.5, "direction": "ABOVE"}},
            "duration_s": 5.0,
            "auto_close": True,
        },
    )
    assert data["status"] == "completed"


async def test_e2e_stream_portfolio(mcp_client):
    assert _ws_enabled(), "Full e2e needs streaming: set CAP_WS_ENABLED=true in the demo .env."
    data = await _call(
        mcp_client, "cap_stream_portfolio", {"duration_s": 3.0, "update_interval_s": 0.0}
    )
    assert data["status"] in {"completed", "no_positions"}


# ---- 0.9.0 proofs: several EPICs, prices in the portfolio ----

CRYPTO = ("BTCUSD", "ETHUSD")


async def _skip_unless_streaming(client):
    from tests.e2e.helpers import read_policy

    if not (await read_policy(client))["streaming_enabled"]:
        pytest.skip("streaming is disabled in the env file (set CAP_WS_ENABLED=true)")


async def test_e2e_stream_two_epics(mcp_client):
    await _skip_unless_streaming(mcp_client)
    data = await _call(
        mcp_client,
        "cap_stream_prices",
        {"epics": list(CRYPTO), "duration_s": 6.0, "update_interval_s": 0.0},
    )
    assert data.get("status") == "completed", data
    seen = {t["epic"] for t in data["ticks"]}
    assert seen == set(CRYPTO), (
        f"expected ticks for {sorted(CRYPTO)} in 6 s, got ticks for {sorted(seen)}; "
        f"{data['ticks_received']} ticks received"
    )


async def test_e2e_portfolio_stream_has_prices(mcp_client):
    from tests.e2e import helpers

    await _skip_unless_streaming(mcp_client)
    helpers.require_trading("BTCUSD")
    facts = await helpers.market_facts(mcp_client, "BTCUSD")
    before_ids = await helpers.position_ids(mcp_client)
    try:
        executed = await helpers.open_position(mcp_client, "BTCUSD", facts["min_size"])
        deal_id = executed.get("position_deal_id")
        assert deal_id, f"no position_deal_id after opening a position: {executed}"
        data = await _call(
            mcp_client, "cap_stream_portfolio", {"duration_s": 4.0, "update_interval_s": 0.0}
        )
        assert data.get("status") == "completed", data
        rows = [p for s in data["snapshots"] for p in s["positions"] if p["deal_id"] == deal_id]
        assert rows, f"position {deal_id} not in any snapshot: {data['snapshots']}"
        for key in ("current_price", "pnl"):
            assert key in rows[0], f"snapshot position has no {key!r}: {rows[0]}"
        assert isinstance(rows[0]["current_price"], int | float), rows[0]
    finally:
        await _cleanup_new(
            helpers.new_positions_lister(mcp_client, before_ids),
            helpers.position_closer(mcp_client),
            "positions",
        )
