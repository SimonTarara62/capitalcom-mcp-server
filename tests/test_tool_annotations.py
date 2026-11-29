"""Titles and behaviour annotations on every tool (single source of truth below)."""

import pytest

READ_ONLY = {
    "cap_session_status", "cap_session_ping", "cap_market_search", "cap_market_get",
    "cap_market_navigation_root", "cap_market_navigation_node", "cap_market_prices",
    "cap_market_sentiment", "cap_account_list", "cap_account_preferences_get",
    "cap_account_history_activity", "cap_account_history_transactions",
    "cap_trade_positions_list", "cap_trade_positions_get", "cap_trade_orders_list",
    "cap_trade_confirm_get", "cap_trade_confirm_wait", "cap_trade_preview_position",
    "cap_trade_preview_working_order", "cap_watchlists_list", "cap_watchlists_get",
    "cap_stream_prices", "cap_stream_candles", "cap_stream_alerts", "cap_stream_portfolio",
    "search", "fetch",
}
DESTRUCTIVE = {
    "cap_trade_execute_position", "cap_trade_execute_working_order",
    "cap_trade_positions_close", "cap_trade_orders_cancel", "cap_trade_positions_amend",
    "cap_trade_orders_amend", "cap_watchlists_delete", "cap_watchlists_remove_market",
    "cap_account_preferences_set",
}
STATE_NOT_DESTRUCTIVE = {
    "cap_session_login", "cap_session_logout", "cap_session_switch_account",
    "cap_watchlists_create", "cap_watchlists_add_market", "cap_account_demo_topup",
}
IDEMPOTENT_WRITES = {
    "cap_session_logout", "cap_session_switch_account",
    "cap_account_preferences_set", "cap_trade_orders_amend",
}
CLOSED_WORLD = {"cap_session_status"}

EXPECTED: dict[str, dict[str, bool]] = {}
for _n in READ_ONLY:
    EXPECTED[_n] = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
for _n in DESTRUCTIVE:
    EXPECTED[_n] = {
        "readOnlyHint": False, "destructiveHint": True, "idempotentHint": _n in IDEMPOTENT_WRITES,
    }
for _n in STATE_NOT_DESTRUCTIVE:
    EXPECTED[_n] = {
        "readOnlyHint": False, "destructiveHint": False, "idempotentHint": _n in IDEMPOTENT_WRITES,
    }
for _n in EXPECTED:
    EXPECTED[_n]["openWorldHint"] = _n not in CLOSED_WORLD

HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


async def _tools(client):
    return {t.name: t for t in await client.list_tools()}


def _ann(tool) -> dict:
    a = tool.annotations
    return a.model_dump(by_alias=True) if hasattr(a, "model_dump") else dict(a or {})


async def test_all_42_tools_have_title_and_annotations(client):
    tools = await _tools(client)
    assert len(tools) == 42
    for name, t in tools.items():
        assert isinstance(t.title, str) and t.title.strip(), name
        ann = _ann(t)
        for h in HINTS:
            assert isinstance(ann.get(h), bool), (name, h)


@pytest.mark.parametrize("name", sorted(EXPECTED))
async def test_classification_matches_table(client, name):
    tools = await _tools(client)
    ann = _ann(tools[name])
    assert {h: ann[h] for h in HINTS} == EXPECTED[name]


async def test_titles_are_unique(client):
    titles = [t.title for t in (await _tools(client)).values()]
    assert len(set(titles)) == len(titles)


async def test_table_covers_exactly_the_registered_tools(client):
    assert set(EXPECTED) == set(await _tools(client))
    assert len(READ_ONLY) == 27 and len(DESTRUCTIVE) == 9 and len(STATE_NOT_DESTRUCTIVE) == 6


async def test_server_info_reports_package_version(patch_app):
    from fastmcp import Client

    from capital_mcp import __version__
    from capital_mcp.server import mcp

    async with Client(mcp, mode="legacy") as c:
        assert c.initialize_result.server_info.version == __version__
