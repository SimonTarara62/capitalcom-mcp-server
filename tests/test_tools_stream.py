from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.asyncio


def _tick(epic, bid, offer):
    return SimpleNamespace(
        epic=epic, bid=bid, offer=offer,
        model_dump=lambda: {"epic": epic, "bid": bid, "offer": offer},
    )


async def _aiter(items):
    for it in items:
        yield it


async def test_stream_prices_collects_ticks(client, fake_app):
    fake_app.stream.prices = lambda epics, duration=300.0: _aiter(
        [_tick("GOLD", 2000, 2001), _tick("GOLD", 2002, 2003)]
    )
    result = await client.call_tool(
        "cap_stream_prices", {"epics": ["GOLD"], "duration_s": 1.0, "update_interval_s": 0.0}
    )
    assert result.data["status"] == "completed"
    assert result.data["ticks_received"] == 2


async def test_stream_prices_rejects_too_many_epics(client, fake_app):
    result = await client.call_tool(
        "cap_stream_prices", {"epics": [f"E{i}" for i in range(41)]}
    )
    assert "error" in result.data
    assert result.data["code"] == "INVALID_REQUEST"


async def test_stream_prices_throttles_each_epic_on_its_own_clock(client, fake_app):
    import asyncio

    async def ticks():
        await asyncio.sleep(0.08)  # past the interval for both EPICs
        yield _tick("GOLD", 1, 2)
        yield _tick("SILVER", 1, 2)  # arrives right after GOLD: must not be throttled by it

    fake_app.stream.prices = lambda epics, duration=300.0: ticks()
    result = await client.call_tool(
        "cap_stream_prices",
        {"epics": ["GOLD", "SILVER"], "duration_s": 1.0, "update_interval_s": 0.05},
    )
    assert {t["epic"] for t in result.data["ticks"]} == {"GOLD", "SILVER"}


async def test_stream_prices_interval_still_drops_early_ticks_per_epic(client, fake_app):
    ticks = [_tick("GOLD", 1, 2), _tick("SILVER", 1, 2)] * 3
    fake_app.stream.prices = lambda epics, duration=300.0: _aiter(ticks)
    result = await client.call_tool(
        "cap_stream_prices",
        {"epics": ["GOLD", "SILVER"], "duration_s": 1.0, "update_interval_s": 3600.0},
    )
    assert result.data["ticks_received"] == 0


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("cap_stream_prices", {"epics": []}),
        ("cap_stream_candles", {"epics": [], "resolutions": ["MINUTE"]}),
        ("cap_stream_candles", {"epics": ["GOLD"], "resolutions": []}),
        ("cap_stream_candles", {"epics": [f"E{i}" for i in range(41)], "resolutions": ["MINUTE"]}),
        ("cap_stream_alerts", {"alerts": {}}),
        (
            "cap_stream_alerts",
            {"alerts": {f"E{i}": {"level": 1.0, "direction": "ABOVE"} for i in range(41)}},
        ),
    ],
)
async def test_stream_refusals_carry_invalid_request_code(client, fake_app, tool, args):
    result = await client.call_tool(tool, args)
    assert result.data["code"] == "INVALID_REQUEST"
    assert result.data["error"] and result.data["message"]


async def test_stream_candles_collects_bars(client, fake_app):
    def _bar(epic, close):
        return SimpleNamespace(
            epic=epic, close=close,
            model_dump=lambda: {"epic": epic, "close": close, "resolution": "MINUTE"},
        )

    fake_app.stream.candles = lambda epics, resolutions, bar_type="classic", duration=300.0: _aiter(
        [_bar("GOLD", 2000), _bar("GOLD", 2001)]
    )
    result = await client.call_tool(
        "cap_stream_candles",
        {"epics": ["GOLD"], "resolutions": ["MINUTE"], "duration_s": 1.0, "update_interval_s": 0.0},
    )
    assert result.data["status"] == "completed"
    assert result.data["bars_received"] == 2


async def test_stream_alerts_triggers(client, fake_app):
    fake_app.stream.prices = lambda epics, duration=300.0: _aiter([_tick("GOLD", 2050, 2052)])
    result = await client.call_tool(
        "cap_stream_alerts",
        {"alerts": {"GOLD": {"level": 2049.0, "direction": "ABOVE"}}, "duration_s": 1.0},
    )
    assert result.data["alerts_triggered"] == 1


_STREAM_CALLS = [
    ("cap_stream_prices", {"epics": ["GOLD"]}, "prices"),
    ("cap_stream_candles", {"epics": ["GOLD"], "resolutions": ["MINUTE"]}, "candles"),
    (
        "cap_stream_alerts",
        {"alerts": {"GOLD": {"level": 1.0, "direction": "ABOVE"}}},
        "prices",
    ),
    ("cap_stream_portfolio", {}, "portfolio_snapshots"),
]


@pytest.mark.parametrize(("tool", "args", "method"), _STREAM_CALLS)
async def test_stream_rejects_duration_over_max(client, fake_app, tool, args, method):
    calls = []

    def _spy(*a, **kw):
        calls.append(kw)
        return _aiter([])

    setattr(fake_app.stream, method, _spy)
    result = await client.call_tool(tool, {**args, "duration_s": 601})
    assert result.data["code"] == "INVALID_DURATION"
    assert result.data["error"] == "Invalid duration"
    assert calls == []


@pytest.mark.parametrize(("tool", "args", "method"), _STREAM_CALLS)
async def test_stream_default_duration_is_30(client, fake_app, tool, args, method):
    calls = []

    def _spy(*a, **kw):
        calls.append(kw)
        return _aiter([])

    setattr(fake_app.stream, method, _spy)
    await client.call_tool(tool, args)
    assert calls and calls[0]["duration"] == 30.0


def _failing(exc):
    def _factory(*a, **kw):
        async def _gen():
            raise exc
            yield  # pragma: no cover

        return _gen()

    return _factory


@pytest.mark.parametrize(("tool", "args", "method"), _STREAM_CALLS)
async def test_stream_error_carries_sdk_code(client, fake_app, tool, args, method):
    from capital_cli.core.errors import SessionError

    setattr(fake_app.stream, method, _failing(SessionError("expired")))
    result = await client.call_tool(tool, args)
    assert result.data["code"] == "SESSION_EXPIRED"
    assert "error" in result.data


@pytest.mark.parametrize(("tool", "args", "method"), _STREAM_CALLS)
async def test_stream_error_code_is_internal_error_for_other_exceptions(
    client, fake_app, tool, args, method
):
    setattr(fake_app.stream, method, _failing(RuntimeError("boom")))
    result = await client.call_tool(tool, args)
    assert result.data["code"] == "INTERNAL_ERROR"
    assert result.data["message"] == "boom"


async def test_stream_alerts_caps_results_and_flags_truncation(client, fake_app):
    fake_app.stream.prices = lambda epics, duration=300.0: _aiter(
        [_tick("GOLD", 2050, 2052) for _ in range(250)]
    )
    result = await client.call_tool(
        "cap_stream_alerts",
        {"alerts": {"GOLD": {"level": 2049.0, "direction": "ABOVE"}}, "duration_s": 1.0},
    )
    assert len(result.data["triggered_alerts"]) == 100
    assert result.data["alerts_triggered"] == 250
    assert result.data["truncated"] is True


async def test_stream_alerts_not_truncated_when_few(client, fake_app):
    fake_app.stream.prices = lambda epics, duration=300.0: _aiter(
        [_tick("GOLD", 2050, 2052) for _ in range(3)]
    )
    result = await client.call_tool(
        "cap_stream_alerts",
        {"alerts": {"GOLD": {"level": 2049.0, "direction": "ABOVE"}}, "duration_s": 1.0},
    )
    assert len(result.data["triggered_alerts"]) == 3
    assert result.data["alerts_triggered"] == 3
    assert result.data["truncated"] is False


@pytest.mark.parametrize(("n", "flag"), [(100, False), (101, True)])
async def test_stream_alerts_truncated_boundary(client, fake_app, n, flag):
    fake_app.stream.prices = lambda epics, duration=300.0: _aiter(
        [_tick("GOLD", 2050, 2052) for _ in range(n)]
    )
    result = await client.call_tool(
        "cap_stream_alerts",
        {"alerts": {"GOLD": {"level": 2049.0, "direction": "ABOVE"}}, "duration_s": 1.0},
    )
    assert len(result.data["triggered_alerts"]) == 100
    assert result.data["alerts_triggered"] == n
    assert result.data["truncated"] is flag


async def test_stream_candles_throttles_per_epic_and_resolution(client, fake_app):
    import asyncio

    def _bar(epic, res):
        return SimpleNamespace(
            epic=epic, resolution=res,
            model_dump=lambda: {"epic": epic, "resolution": res},
        )

    async def bars():
        await asyncio.sleep(0.08)
        yield _bar("GOLD", "MINUTE")
        yield _bar("SILVER", "MINUTE")
        yield _bar("GOLD", "HOUR")
        yield _bar("GOLD", "MINUTE")  # same key again inside the interval: dropped

    fake_app.stream.candles = lambda epics, resolutions, bar_type="classic", duration=300.0: bars()
    result = await client.call_tool(
        "cap_stream_candles",
        {
            "epics": ["GOLD", "SILVER"], "resolutions": ["MINUTE", "HOUR"],
            "duration_s": 1.0, "update_interval_s": 0.05,
        },
    )
    kept = {(b["epic"], b["resolution"]) for b in result.data["bars"]}
    assert kept == {("GOLD", "MINUTE"), ("SILVER", "MINUTE"), ("GOLD", "HOUR")}
    assert result.data["bars_received"] == 3


async def test_stream_descriptions_say_per_epic(client):
    tools = {t.name: t for t in await client.list_tools()}
    for name in ("cap_stream_prices", "cap_stream_candles"):
        text = tools[name].description + tools[name].input_schema["properties"][
            "update_interval_s"
        ]["description"]
        assert "per EPIC" in text, name


_ROW = {
    "deal_id": "D1", "epic": "GOLD", "direction": "BUY", "size": 0.5, "open_level": 2000.0,
    "current_price": 2010.0, "pnl": 5.0, "currency": "USD",
}  # fmt: skip


def _snapshot(rows, total, ts):
    from capital_cli.core.models import PortfolioSnapshot

    return PortfolioSnapshot(positions=rows, total_pnl=total, timestamp=ts)


async def test_stream_portfolio_returns_prices_and_pnl_per_position(client, fake_app):
    calls = []
    second = {**_ROW, "deal_id": "D2", "epic": "SILVER", "extra": "dropped"}

    def snapshots(**kw):
        calls.append(kw)
        return _aiter([
            _snapshot([_ROW], 5.0, "2026-11-29T10:00:00Z"),
            _snapshot([_ROW, second], 10.0, "2026-11-29T10:00:05Z"),
        ])  # fmt: skip

    fake_app.stream.portfolio_snapshots = snapshots
    data = (
        await client.call_tool("cap_stream_portfolio", {"duration_s": 3, "update_interval_s": 2})
    ).data
    assert calls == [{"duration": 3.0, "interval": 2.0}]
    assert data["status"] == "completed"
    assert data["duration_s"] == 3.0
    assert data["snapshots_collected"] == 2
    assert data["positions_monitored"] == 1  # open when monitoring started
    assert data["snapshots"][0] == {
        "timestamp": "2026-11-29T10:00:00Z", "total_pnl": 5.0, "positions": [_ROW]
    }
    assert data["snapshots"][1]["positions"][1] == {k: second[k] for k in _ROW}
    fake_app.trading.list_positions.assert_not_awaited()


async def test_stream_portfolio_positions_monitored_counts_the_first_snapshot(client, fake_app):
    later = [_ROW, {**_ROW, "deal_id": "D2"}, {**_ROW, "deal_id": "D3"}]
    fake_app.stream.portfolio_snapshots = lambda **kw: _aiter(
        [_snapshot([_ROW], 5.0, "t0"), _snapshot(later, 9.0, "t1")]
    )
    data = (await client.call_tool("cap_stream_portfolio", {"duration_s": 1})).data
    assert data["positions_monitored"] == 1


@pytest.mark.parametrize("interval", [0, -5, 0.5])
async def test_stream_portfolio_interval_has_a_floor_of_one_second(client, fake_app, interval):
    calls = []

    def snapshots(**kw):
        calls.append(kw)
        return _aiter([])

    fake_app.stream.portfolio_snapshots = snapshots
    await client.call_tool("cap_stream_portfolio", {"duration_s": 1, "update_interval_s": interval})
    assert calls == [{"duration": 1.0, "interval": 1.0}]


async def test_stream_portfolio_interval_above_one_is_kept(client, fake_app):
    calls = []

    def snapshots(**kw):
        calls.append(kw)
        return _aiter([])

    fake_app.stream.portfolio_snapshots = snapshots
    await client.call_tool("cap_stream_portfolio", {"duration_s": 1, "update_interval_s": 7})
    assert calls[0]["interval"] == 7.0


async def test_stream_portfolio_error_keeps_the_snapshots_collected(client, fake_app):
    from capital_cli.core.errors import CapitalCLIError, ErrorCode

    def snapshots(**kw):
        async def gen():
            yield _snapshot([_ROW], 5.0, "t0")
            yield _snapshot([_ROW], 6.0, "t1")
            raise CapitalCLIError(ErrorCode.UPSTREAM_ERROR, "HTTP 500: boom")

        return gen()

    fake_app.stream.portfolio_snapshots = snapshots
    data = (await client.call_tool("cap_stream_portfolio", {"duration_s": 1})).data
    assert data["code"] == "UPSTREAM_ERROR"
    assert data["error"] == "Portfolio streaming failed"
    assert data["snapshots_before_error"] == 2  # a count, like ticks_before_error
    assert [s["timestamp"] for s in data["snapshots"]] == ["t0", "t1"]
    assert data["snapshots"][1]["total_pnl"] == 6.0


async def test_stream_portfolio_interval_description_states_the_floor(client):
    tools = {t.name: t for t in await client.list_tools()}
    text = tools["cap_stream_portfolio"].input_schema["properties"]["update_interval_s"]["description"]
    assert "below 1 are treated as 1" in text
    assert "re-reads the open positions" in text
    assert "positions_monitored" in tools["cap_stream_portfolio"].description


async def test_stream_portfolio_keeps_the_last_20_snapshots(client, fake_app):
    fake_app.stream.portfolio_snapshots = lambda **kw: _aiter(
        [_snapshot([_ROW], float(i), f"t{i}") for i in range(25)]
    )
    data = (await client.call_tool("cap_stream_portfolio", {"duration_s": 1})).data
    assert data["snapshots_collected"] == 25
    assert [s["timestamp"] for s in data["snapshots"]] == [f"t{i}" for i in range(5, 25)]


async def test_stream_portfolio_without_positions_says_so(client, fake_app):
    fake_app.stream.portfolio_snapshots = lambda **kw: _aiter([])
    data = (await client.call_tool("cap_stream_portfolio", {"duration_s": 1})).data
    assert data == {"status": "no_positions", "message": "No open positions.", "positions": []}


async def test_stream_portfolio_streaming_disabled_is_data_with_its_code(client, fake_app):
    from capital_cli.core.errors import ErrorCode, SessionError

    message = "WebSocket streaming is disabled. Set CAP_WS_ENABLED=true to enable."
    fake_app.stream.portfolio_snapshots = _failing(
        SessionError(message, code=ErrorCode.STREAMING_DISABLED)
    )
    data = (await client.call_tool("cap_stream_portfolio", {"duration_s": 1})).data
    assert data["code"] == "STREAMING_DISABLED"
    assert data["message"] == message
    assert data["error"] == "Portfolio streaming failed"
