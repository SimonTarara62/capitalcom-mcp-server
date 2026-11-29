from types import SimpleNamespace
from unittest.mock import AsyncMock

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
    ("cap_stream_portfolio", {}, "portfolio"),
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
    if method == "portfolio":
        fake_app.trading.list_positions = AsyncMock(
            return_value={"positions": [{"market": {"epic": "GOLD"}}]}
        )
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
    if method == "portfolio":
        fake_app.trading.list_positions = AsyncMock(
            return_value={"positions": [{"market": {"epic": "GOLD"}}]}
        )
    result = await client.call_tool(tool, args)
    assert result.data["code"] == "SESSION_EXPIRED"
    assert "error" in result.data


@pytest.mark.parametrize(("tool", "args", "method"), _STREAM_CALLS)
async def test_stream_error_code_is_internal_error_for_other_exceptions(
    client, fake_app, tool, args, method
):
    setattr(fake_app.stream, method, _failing(RuntimeError("boom")))
    if method == "portfolio":
        fake_app.trading.list_positions = AsyncMock(
            return_value={"positions": [{"market": {"epic": "GOLD"}}]}
        )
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
