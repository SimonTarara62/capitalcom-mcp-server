import pytest

pytestmark = pytest.mark.asyncio


async def test_market_search_joins_epics(client, fake_app):
    fake_app.markets.search.return_value = {"markets": [{"epic": "GOLD"}]}
    result = await client.call_tool(
        "cap_market_search", {"search_term": "gold", "epics": ["GOLD", "SILVER"], "limit": 10}
    )
    fake_app.markets.search.assert_awaited_once_with("gold", epics="GOLD,SILVER", limit=10)
    assert result.data == {"markets": [{"epic": "GOLD"}]}


async def test_market_prices_maps_max_to_max_candles(client, fake_app):
    fake_app.markets.prices.return_value = {"prices": []}
    await client.call_tool("cap_market_prices", {"epic": "GOLD", "max": 30})
    fake_app.markets.prices.assert_awaited_once_with(
        "GOLD", resolution="MINUTE_15", max_candles=30, from_date=None, to_date=None
    )


async def test_market_prices_default_is_compact_50(client, fake_app):
    fake_app.markets.prices.return_value = {
        "prices": [
            {
                "snapshotTimeUTC": "2026-11-27T10:00:00",
                "openPrice": {"bid": 1.0, "ask": 1.2},
                "highPrice": {"bid": 2.0, "ask": 2.2},
                "lowPrice": {"bid": 0.5, "ask": 0.7},
                "closePrice": {"bid": 1.5, "ask": 1.7},
                "lastTradedVolume": 7,
            }
        ]
    }
    result = await client.call_tool("cap_market_prices", {"epic": "GOLD"})
    fake_app.markets.prices.assert_awaited_once_with(
        "GOLD", resolution="MINUTE_15", max_candles=50, from_date=None, to_date=None
    )
    assert result.data["format"] == "compact"
    assert result.data["count"] == 1
    assert result.data["candles"] == [["2026-11-27T10:00:00", 1.1, 2.1, 0.6, 1.6, 7]]


async def test_market_prices_full_returns_sdk_result_unchanged(client, fake_app):
    sentinel = {"prices": [{"snapshotTimeUTC": "t"}], "instrumentType": "X"}
    fake_app.markets.prices.return_value = sentinel
    result = await client.call_tool("cap_market_prices", {"epic": "GOLD", "format": "full"})
    assert result.data == sentinel


async def test_market_prices_bad_format_is_tool_error_before_broker_call(client, fake_app):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_prices", {"epic": "GOLD", "format": "tiny"})
    # Either rejection path (schema enum or our own check) must name both values.
    assert "compact" in str(exc.value)
    assert "full" in str(exc.value)
    fake_app.markets.prices.assert_not_awaited()


async def test_market_prices_format_is_enum_in_schema(client):
    tools = {t.name: t for t in await client.list_tools()}
    prop = tools["cap_market_prices"].input_schema["properties"]["format"]
    assert prop["enum"] == ["compact", "full"]


async def test_market_sentiment_wraps_single_id(client, fake_app):
    fake_app.markets.sentiment.return_value = {"longPositionPercentage": 60}
    await client.call_tool("cap_market_sentiment", {"market_id": "GOLD"})
    fake_app.markets.sentiment.assert_awaited_once_with(["GOLD"])


async def test_market_prices_own_format_check_names_code_and_values(fake_app):
    from fastmcp.exceptions import ToolError

    from capital_mcp import server

    expected = r"^INVALID_REQUEST: format must be 'compact' or 'full' \(got 'tiny'\)\.$"
    with pytest.raises(ToolError, match=expected):
        await server.cap_market_prices(epic="GOLD", format="tiny")
    fake_app.markets.prices.assert_not_awaited()


@pytest.mark.parametrize("args", [{}, {"search_term": "  "}, {"epics": []}])
async def test_market_search_needs_a_term_or_epics(client, fake_app, args):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_search", args)
    assert str(exc.value) == "INVALID_REQUEST: give search_term or epics."
    fake_app.markets.search.assert_not_awaited()
