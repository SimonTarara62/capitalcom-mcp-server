"""Offline tests of the e2e helper that waits for ticks of several markets."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.e2e.helpers import stream_until_all_tick

EPICS = ["BTCUSD", "ETHUSD"]


class _Client:
    """Answers cap_stream_prices with one prepared result per call."""

    def __init__(self, *results: dict) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, args: dict) -> SimpleNamespace:
        self.calls.append((name, args))
        return SimpleNamespace(data=self.results[len(self.calls) - 1])


def _stream(*epics: str, received: int | None = None) -> dict:
    ticks = [{"epic": epic} for epic in epics]
    count = len(ticks) if received is None else received
    return {"status": "completed", "ticks": ticks, "ticks_received": count}


async def test_the_first_stream_with_a_tick_of_every_market_is_returned():
    both = _stream("ETHUSD", "BTCUSD", "BTCUSD")
    client = _Client(_stream("BTCUSD", "BTCUSD"), both, _stream("BTCUSD"))
    assert await stream_until_all_tick(client, EPICS, attempts=3, duration_s=10.0) is both
    assert [name for name, _ in client.calls] == ["cap_stream_prices"] * 2
    # One kept tick per market and second: 10 s stay far below the 100 ticks the tool returns.
    assert client.calls[0][1] == {"epics": EPICS, "duration_s": 10.0, "update_interval_s": 1.0}


async def test_a_tick_of_another_market_does_not_hide_that_every_market_ticked():
    with_extra = _stream("BTCUSD", "GOLD", "ETHUSD")
    client = _Client(with_extra)
    assert await stream_until_all_tick(client, EPICS, attempts=3, duration_s=10.0) is with_extra


async def test_streams_that_missed_a_market_are_printed_when_a_later_one_passes(capsys):
    client = _Client(_stream("BTCUSD", received=4), _stream(*EPICS))
    await stream_until_all_tick(client, EPICS, attempts=3, duration_s=10.0)
    assert "(['BTCUSD'], 4)" in capsys.readouterr().out


async def test_a_market_that_never_ticks_fails_after_the_last_attempt():
    client = _Client(_stream("BTCUSD", received=250), _stream(), _stream("ETHUSD"))
    with pytest.raises(AssertionError) as failure:
        await stream_until_all_tick(client, EPICS, attempts=3, duration_s=10.0)
    assert len(client.calls) == 3
    text = str(failure.value)
    assert "3 streams of 10.0 s" in text
    # Each stream: the markets among the returned ticks, and how many ticks the stream kept.
    assert "[(['BTCUSD'], 250), ([], 0), (['ETHUSD'], 1)]" in text


async def test_a_stream_that_did_not_complete_fails_at_once():
    client = _Client({"error": "Streaming failed", "code": "UPSTREAM_ERROR"}, _stream(*EPICS))
    with pytest.raises(AssertionError, match="Streaming failed"):
        await stream_until_all_tick(client, EPICS, attempts=3, duration_s=10.0)
    assert len(client.calls) == 1


async def test_a_stream_that_did_not_complete_after_a_miss_is_not_repeated():
    client = _Client(_stream("BTCUSD"), {"error": "Streaming failed"}, _stream(*EPICS))
    with pytest.raises(AssertionError, match="Streaming failed"):
        await stream_until_all_tick(client, EPICS, attempts=3, duration_s=10.0)
    assert len(client.calls) == 2
