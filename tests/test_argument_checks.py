"""Local argument checks: refused before any broker call or connection (re-test items).

Alerts need a positive level and ABOVE/BELOW; prices need max 1-1000 and the broker's exact
date form; history needs last_period of at least 1; EPICs are upper-cased before use.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError


def _never(*_args, **_kwargs):
    raise AssertionError("no stream may be opened")


# ---- C1: cap_stream_alerts ---------------------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [{"level": 1, "direction": "UP"}, {"level": 1}, {"level": 1, "direction": None},
     {"level": 1, "direction": 5}],
)  # fmt: skip
async def test_alert_direction_must_be_above_or_below(client, fake_app, spec):
    fake_app.stream.prices = _never
    data = (await client.call_tool("cap_stream_alerts", {"alerts": {"btcusd": spec}})).data
    assert data == {
        "error": "Invalid alert",
        "code": "INVALID_REQUEST",
        "message": "alert for BTCUSD: direction must be ABOVE or BELOW.",
    }
    fake_app.session.ensure_logged_in.assert_not_awaited()


@pytest.mark.parametrize("level", [0, -5, None, "abc", True, float("inf"), "nan"])
async def test_alert_level_must_be_a_positive_number(client, fake_app, level):
    fake_app.stream.prices = _never
    alerts = {"GOLD": {"level": level, "direction": "ABOVE"}}
    if level is None:
        alerts = {"GOLD": {"direction": "ABOVE"}}
    data = (await client.call_tool("cap_stream_alerts", {"alerts": alerts})).data
    assert data["code"] == "INVALID_REQUEST"
    assert data["message"] == "alert for GOLD: level must be a positive number."


def _tick(epic, bid, offer):
    return SimpleNamespace(epic=epic, bid=bid, offer=offer)


async def test_alert_direction_is_case_insensitive_and_epics_upper_cased(client, fake_app):
    seen = {}

    def prices(epics, duration=300.0):
        seen["epics"] = epics

        async def gen():
            yield _tick("GOLD", 2050, 2052)

        return gen()

    fake_app.stream.prices = prices
    data = (
        await client.call_tool(
            "cap_stream_alerts", {"alerts": {" gold ": {"level": "2000", "direction": "above"}}}
        )
    ).data
    assert seen["epics"] == ["GOLD"]
    assert data["alerts_triggered"] == 1
    assert data["triggered_alerts"][0]["condition"] == "LEVEL_ABOVE"


# ---- C2: history last_period -------------------------------------------------------------


@pytest.mark.parametrize("tool", ["cap_account_history_activity", "cap_account_history_transactions"])
@pytest.mark.parametrize("last_period", [0, -5])
async def test_last_period_below_one_is_refused(client, fake_app, tool, last_period):
    with pytest.raises(ToolError) as exc:
        await client.call_tool(tool, {"last_period": last_period})
    assert str(exc.value) == "INVALID_REQUEST: last_period must be between 1 and 86400 seconds."
    fake_app.session.ensure_logged_in.assert_not_awaited()
    assert fake_app.accounts.mock_calls == []


@pytest.mark.parametrize("tool", ["cap_account_history_activity", "cap_account_history_transactions"])
async def test_last_period_is_not_checked_when_dates_are_given(client, fake_app, tool):
    fake_app.accounts.history_activity.return_value = {"activities": []}
    fake_app.accounts.history_transactions.return_value = {"transactions": []}
    await client.call_tool(tool, {"last_period": 0, "from_date": "2026-11-01T00:00:00"})
    assert fake_app.accounts.mock_calls != []


# ---- C3: cap_market_prices ---------------------------------------------------------------


@pytest.mark.parametrize("max_", [0, -1, 1001, 5000])
async def test_prices_max_outside_the_range_is_refused(client, fake_app, max_):
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_prices", {"epic": "GOLD", "max": max_})
    assert str(exc.value) == "INVALID_REQUEST: max must be between 1 and 1000."
    fake_app.markets.prices.assert_not_awaited()


@pytest.mark.parametrize("name", ["from_date", "to_date"])
@pytest.mark.parametrize(
    "value", ["2026-11-29", "2026-11-29T10:00", "2026-11-29 10:00:00", "2026-11-29T10:00:00.",
              "2026-11-29T10:00:00ZZ", "2026-11-29T10:00:00+00:00", "2026-11-29T10:00:00Z.000",
              "yesterday", ""],
)  # fmt: skip
async def test_prices_dates_must_have_the_broker_form(client, fake_app, name, value):
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_prices", {"epic": "GOLD", name: value})
    assert str(exc.value) == f"INVALID_REQUEST: {name} must look like 2026-11-29T10:00:00 (UTC)."
    fake_app.markets.prices.assert_not_awaited()


@pytest.mark.parametrize(
    "value", ["2026-11-29T10:00:00Z", "2026-11-29T10:00:00.000", "2026-11-29T10:00:00.123456Z"]
)
async def test_prices_dates_drop_a_trailing_z_and_fractional_seconds(client, fake_app, value):
    fake_app.markets.prices.return_value = {"prices": []}
    await client.call_tool("cap_market_prices", {"epic": "GOLD", "from_date": value, "to_date": value})
    fake_app.markets.prices.assert_awaited_once_with(
        "GOLD", resolution="MINUTE_15", max_candles=50,
        from_date="2026-11-29T10:00:00", to_date="2026-11-29T10:00:00",
    )  # fmt: skip


async def test_prices_valid_arguments_pass_through(client, fake_app):
    fake_app.markets.prices.return_value = {"prices": []}
    await client.call_tool(
        "cap_market_prices",
        {"epic": "gold", "max": 1000, "from_date": "2026-11-01T00:00:00", "to_date": "2026-11-02T00:00:00"},
    )
    fake_app.markets.prices.assert_awaited_once_with(
        "GOLD", resolution="MINUTE_15", max_candles=1000,
        from_date="2026-11-01T00:00:00", to_date="2026-11-02T00:00:00",
    )  # fmt: skip


async def test_prices_description_states_the_cap_and_resolutions(client):
    tools = {t.name: t for t in await client.list_tools()}
    text = tools["cap_market_prices"].description
    assert "at most 1000 per call" in text
    for resolution in ("MINUTE", "MINUTE_5", "MINUTE_15", "MINUTE_30", "HOUR", "HOUR_4", "DAY", "WEEK"):
        assert resolution in text


# ---- C4: EPICs upper-cased ---------------------------------------------------------------


def _preview_stub(captured):
    async def preview(request):
        captured["epic"] = request.epic
        return SimpleNamespace(
            preview_id="pv", normalized_request={}, checks=[], all_checks_passed=True,
            estimated_entry=None, estimated_risk_notes=None, created_at=datetime.now(UTC),
        )  # fmt: skip

    return preview


async def test_preview_tools_upper_case_the_epic(client, fake_app):
    captured = {}
    fake_app.trading.preview_position = _preview_stub(captured)
    await client.call_tool("cap_trade_preview_position", {"epic": "btcusd", "direction": "BUY", "size": 1})
    assert captured["epic"] == "BTCUSD"
    fake_app.trading.preview_working_order = _preview_stub(captured)
    await client.call_tool(
        "cap_trade_preview_working_order",
        {"epic": " ethusd ", "direction": "BUY", "type": "LIMIT", "level": 1.0, "size": 1},
    )
    assert captured["epic"] == "ETHUSD"


@pytest.mark.parametrize(
    "tool,args,service,method,expected",
    [("cap_market_get", {"epic": "gold"}, "markets", "get", ("GOLD",)),
     ("fetch", {"id": "gold"}, "markets", "get", ("GOLD",)),
     ("cap_watchlists_add_market", {"watchlist_id": "w", "epic": "gold", "confirm": True},
      "watchlists", "add_market", ("w", "GOLD")),
     ("cap_watchlists_remove_market", {"watchlist_id": "w", "epic": "gold", "confirm": True},
      "watchlists", "remove_market", ("w", "GOLD"))],
)  # fmt: skip
async def test_epic_tools_upper_case_the_epic(client, fake_app, tool, args, service, method, expected):
    getattr(getattr(fake_app, service), method).return_value = {}
    await client.call_tool(tool, args)
    assert getattr(getattr(fake_app, service), method).call_args.args == expected


async def test_market_search_upper_cases_each_epic(client, fake_app):
    fake_app.markets.search.return_value = {"markets": []}
    await client.call_tool("cap_market_search", {"epics": ["gold", "Silver"]})
    assert fake_app.markets.search.call_args.kwargs["epics"] == "GOLD,SILVER"


@pytest.mark.parametrize("tool", ["cap_stream_prices", "cap_stream_candles"])
async def test_stream_tools_upper_case_each_epic(client, fake_app, tool):
    seen = {}

    def stream(epics, *args, **kwargs):
        seen["epics"] = epics

        async def gen():
            return
            yield  # pragma: no cover

        return gen()

    fake_app.stream.prices = fake_app.stream.candles = stream
    args = {"epics": ["btcusd", "EthUsd"], "duration_s": 1}
    if tool == "cap_stream_candles":
        args["resolutions"] = ["MINUTE"]
    data = (await client.call_tool(tool, args)).data
    assert seen["epics"] == ["BTCUSD", "ETHUSD"]
    assert data["epics_monitored"] == ["BTCUSD", "ETHUSD"]


async def test_market_cache_resource_upper_cases_the_epic(client, fake_app):
    fake_app.markets.get.return_value = {}
    await client.read_resource("cap://market-cache/gold")
    fake_app.markets.get.assert_awaited_once_with("GOLD")
