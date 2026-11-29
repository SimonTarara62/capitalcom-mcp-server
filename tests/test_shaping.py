import json

import pytest
from fastmcp.exceptions import ToolError

from capital_mcp.shaping import (
    MAX_ALERT_RESULTS,
    compact_candles,
    invalid_duration,
    require_changes,
    with_account,
)


def _candle(t, o, h, low, c, v=7):
    def side(x):
        return {"bid": x, "ask": x + 0.2}

    return {
        "snapshotTimeUTC": t,
        "openPrice": side(o),
        "highPrice": side(h),
        "lowPrice": side(low),
        "closePrice": side(c),
        "lastTradedVolume": v,
    }


def test_compact_shape():
    raw = {
        "prices": [
            _candle("2026-11-27T10:00:00", 1.0, 2.0, 0.5, 1.5),
            _candle("2026-11-27T10:15:00", 1.5, 2.5, 1.0, 2.0, v=9),
        ],
        "instrumentType": "COMMODITIES",
    }
    assert compact_candles(raw, epic="GOLD", resolution="MINUTE_15") == {
        "epic": "GOLD",
        "resolution": "MINUTE_15",
        "format": "compact",
        "count": 2,
        "columns": ["t", "o", "h", "l", "c", "v"],
        "candles": [
            ["2026-11-27T10:00:00", 1.1, 2.1, 0.6, 1.6, 7],
            ["2026-11-27T10:15:00", 1.6, 2.6, 1.1, 2.1, 9],
        ],
    }


def test_compact_strips_float_noise_but_keeps_precision():
    raw = {"prices": [_candle("t", 1.0, 1.0, 1.0, 1.0)]}
    raw["prices"][0]["openPrice"] = {"bid": 1.123456, "ask": 1.123461}
    out = compact_candles(raw, epic="EURUSD", resolution="HOUR")
    assert out["candles"][0][1] == 1.1234585
    raw["prices"][0]["openPrice"] = {"bid": 0.1, "ask": 0.2}
    assert compact_candles(raw, epic="X", resolution="HOUR")["candles"][0][1] == 0.15


def test_compact_keeps_low_priced_instruments_distinct():
    raw = {
        "prices": [
            {
                "snapshotTimeUTC": "t",
                "openPrice": {"bid": 0.00001234, "ask": 0.00001240},
                "highPrice": {"bid": 0.00001250, "ask": 0.00001256},
                "lowPrice": {"bid": 0.00001200, "ask": 0.00001206},
                "closePrice": {"bid": 0.00001220, "ask": 0.00001226},
                "lastTradedVolume": 1,
            }
        ]
    }
    row = compact_candles(raw, epic="X", resolution="HOUR")["candles"][0]
    assert len(set(row[1:5])) == 4
    assert row[1] == 0.00001237


def test_compact_one_side_missing_uses_the_other():
    raw = {"prices": [_candle("t", 1.0, 1.0, 1.0, 1.0)]}
    raw["prices"][0]["openPrice"] = {"bid": 3.5}
    raw["prices"][0]["closePrice"] = {"ask": 4.5, "bid": None}
    out = compact_candles(raw, epic="X", resolution="HOUR")
    assert out["candles"][0][1] == 3.5
    assert out["candles"][0][4] == 4.5


def test_compact_both_sides_missing_gives_none():
    raw = {"prices": [_candle("t", 1.0, 1.0, 1.0, 1.0)]}
    raw["prices"][0]["openPrice"] = {}
    del raw["prices"][0]["lowPrice"]
    out = compact_candles(raw, epic="X", resolution="HOUR")
    assert out["candles"][0][1] is None
    assert out["candles"][0][3] is None


def test_compact_empty_prices():
    out = compact_candles({"prices": []}, epic="X", resolution="DAY")
    assert out["count"] == 0
    assert out["candles"] == []
    assert compact_candles({}, epic="X", resolution="DAY")["count"] == 0


def test_compact_50_gold_like_candles_under_6000_chars():
    prices = [
        _candle(
            f"2026-11-27T{10 + i // 4:02d}:{(i % 4) * 15:02d}:00",
            4012.37 + i,
            4015.81 + i,
            4010.12 + i,
            4013.55 + i,
            1234 + i,
        )
        for i in range(50)
    ]
    out = compact_candles({"prices": prices}, epic="GOLD", resolution="MINUTE_15")
    assert out["count"] == 50
    assert len(json.dumps(out)) < 6000


def test_invalid_duration_accepts_valid():
    for ok in (1, 30, 600):
        assert invalid_duration(ok) is None


def test_invalid_duration_rejects_out_of_range():
    for bad in (0, 0.5, -5, 600.0001, float("nan"), float("inf"), 10_000):
        assert invalid_duration(bad) == {
            "error": "Invalid duration",
            "code": "INVALID_DURATION",
            "message": (
                f"duration_s must be between 1 and 600 seconds (requested: {bad}). "
                "Run several shorter streams for longer monitoring."
            ),
        }


def test_with_account_adds_key_without_mutating_input():
    src = {"preview_id": "pv-1"}
    out = with_account(src, environment="demo", account_id="TEST123")
    assert out == {
        "preview_id": "pv-1",
        "account": {"environment": "demo", "account_id": "TEST123"},
    }
    assert src == {"preview_id": "pv-1"}


def test_with_account_allows_missing_account_id():
    out = with_account({}, environment="live", account_id=None)
    assert out["account"] == {"environment": "live", "account_id": None}


def test_with_account_refuses_existing_account_key():
    import pytest

    with pytest.raises(ValueError):
        with_account({"account": "x"}, environment="demo", account_id="A")


def test_require_changes_refuses_all_none():
    with pytest.raises(ToolError) as exc:
        require_changes({"stop_level": None, "level": None}, tool="cap_x")
    assert str(exc.value) == (
        "INVALID_REQUEST: cap_x needs at least one field to change: stop_level, level."
    )


def test_require_changes_accepts_falsy_real_values():
    require_changes({"trailing_stop": False, "level": None}, tool="cap_x")
    require_changes({"level": 0}, tool="cap_x")


def test_max_alert_results():
    assert MAX_ALERT_RESULTS == 100


def test_position_deal_id_is_none_without_a_usable_confirmation():
    from capital_mcp.shaping import position_deal_id

    for bad in (
        {},
        {"confirmation": {"status": "TIMEOUT"}},
        {"confirmation": {"affectedDeals": []}},
        {"confirmation": {"affectedDeals": ["x"]}},
        {"confirmation": "x"},
    ):
        assert position_deal_id(bad) is None


def test_position_deal_id_needs_accepted_and_an_opened_deal():
    from capital_mcp.shaping import position_deal_id

    def conf(deal_status, deals):
        return {"confirmation": {"dealStatus": deal_status, "affectedDeals": deals}}

    assert position_deal_id(conf("ACCEPTED", [{"dealId": "Y", "status": "OPENED"}])) == "Y"
    assert position_deal_id(conf("REJECTED", [{"dealId": "Y", "status": "OPENED"}])) is None
    assert position_deal_id(conf(None, [{"dealId": "Y", "status": "OPENED"}])) is None
    assert position_deal_id(conf("ACCEPTED", [{"dealId": "Y", "status": "FULLY_CLOSED"}])) is None
    assert position_deal_id(conf("ACCEPTED", [{"dealId": "Y"}])) is None
