"""0.9.1 acceptance follow-ups (issue #58): history cap and clamp, amend inputs, open-position
check at preview, prompt number errors, plain decimals and capitalised refusals."""

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio


# ---- 1: transactions cut by the broker's 100-row cap ------------------------------------


def _rows(n):
    start = datetime(2026, 12, 1, 12, 0, 0)
    return [
        {"date": f"local-{i}", "dateUtc": (start - timedelta(minutes=i)).isoformat(timespec="milliseconds")}
        for i in range(n)
    ]


async def test_transactions_cut_at_the_cap_say_so(client, fake_app):
    rows = _rows(100)
    fake_app.accounts.history_transactions.return_value = {"transactions": rows}
    data = (await client.call_tool("cap_account_history_transactions", {"last_period": 600})).data
    assert data["truncated"] is True
    assert data["oldest_returned"] == rows[-1]["dateUtc"]
    assert data["transactions"] == rows


async def test_oldest_returned_is_the_minimum_even_if_not_sorted(client, fake_app):
    rows = list(reversed(_rows(100)))
    fake_app.accounts.history_transactions.return_value = {"transactions": rows}
    data = (await client.call_tool("cap_account_history_transactions", {})).data
    assert data["oldest_returned"] == rows[0]["dateUtc"]


@pytest.mark.parametrize("count", [0, 1, 99])
async def test_transactions_below_the_cap_are_not_truncated(client, fake_app, count):
    fake_app.accounts.history_transactions.return_value = {"transactions": _rows(count), "x": 1}
    data = (await client.call_tool("cap_account_history_transactions", {})).data
    assert data["truncated"] is False
    assert data["oldest_returned"] is None
    assert data["x"] == 1 and len(data["transactions"]) == count


@pytest.mark.parametrize("payload", [{}, {"transactions": None}, {"transactions": "x"}])
async def test_missing_transactions_still_say_not_truncated(client, fake_app, payload):
    fake_app.accounts.history_transactions.return_value = dict(payload)
    data = (await client.call_tool("cap_account_history_transactions", {})).data
    assert data["truncated"] is False and data["oldest_returned"] is None


async def test_oldest_uses_utc_dates_only_when_some_row_has_them(client, fake_app):
    rows = _rows(99) + [{"date": "2000-01-01T00:00:00"}]
    fake_app.accounts.history_transactions.return_value = {"transactions": rows}
    data = (await client.call_tool("cap_account_history_transactions", {})).data
    assert data["oldest_returned"] == rows[98]["dateUtc"]


async def test_transactions_fall_back_to_date_when_there_is_no_utc_date(client, fake_app):
    rows = [{"date": f"2026-12-01T10:0{i}:00"} for i in range(9, -1, -1)] * 10
    fake_app.accounts.history_transactions.return_value = {"transactions": rows}
    data = (await client.call_tool("cap_account_history_transactions", {})).data
    assert data["truncated"] is True
    assert data["oldest_returned"] == "2026-12-01T10:00:00"


async def test_description_says_what_truncated_means(client):
    tools = {t.name: t for t in await client.list_tools()}
    text = tools["cap_account_history_transactions"].description
    assert "truncated" in text and "oldest_returned" in text and "100" in text


# ---- 2: a to_date in the future is clamped to now ---------------------------------------


@pytest.mark.parametrize("tool", ["cap_account_history_activity", "cap_account_history_transactions"])
@pytest.mark.parametrize("future", ["2099-01-01T00:00:00", "2099-01-01T00:00:00Z", "2099-01-01"])
async def test_future_to_date_is_clamped_to_now(client, fake_app, tool, future):
    fake_app.accounts.history_activity.return_value = {"activities": []}
    fake_app.accounts.history_transactions.return_value = {"transactions": []}
    before = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    await client.call_tool(tool, {"from_date": "2026-11-01T00:00:00", "to_date": future})
    after = datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=1)
    method = getattr(fake_app.accounts, tool.replace("cap_account_", ""))
    sent = method.call_args.kwargs["to_date"]
    assert before <= datetime.strptime(sent, "%Y-%m-%dT%H:%M:%S") <= after
    assert method.call_args.kwargs["from_date"] == "2026-11-01T00:00:00"


@pytest.mark.parametrize("tool", ["cap_account_history_activity", "cap_account_history_transactions"])
@pytest.mark.parametrize("value", [None, "2026-11-02T00:00:00", "2026-11-02T00:00:00Z", "not a date"])
async def test_other_to_dates_are_left_alone(client, fake_app, tool, value):
    fake_app.accounts.history_activity.return_value = {"activities": []}
    fake_app.accounts.history_transactions.return_value = {"transactions": []}
    await client.call_tool(tool, {"to_date": value} if value is not None else {})
    method = getattr(fake_app.accounts, tool.replace("cap_account_", ""))
    assert method.call_args.kwargs["to_date"] == value


@pytest.mark.parametrize("tool", ["cap_account_history_activity", "cap_account_history_transactions"])
@pytest.mark.parametrize("future", ["2099-01-01T00:00:00+02:00", "2099-01-01T00:00:00-05:00"])
async def test_future_aware_to_date_without_from_date_is_clamped(client, fake_app, tool, future):
    fake_app.accounts.history_activity.return_value = {"activities": []}
    fake_app.accounts.history_transactions.return_value = {"transactions": []}
    await client.call_tool(tool, {"to_date": future})
    method = getattr(fake_app.accounts, tool.replace("cap_account_", ""))
    sent = datetime.strptime(method.call_args.kwargs["to_date"], "%Y-%m-%dT%H:%M:%S")
    assert abs((datetime.now(UTC).replace(tzinfo=None) - sent).total_seconds()) < 5
    assert method.call_args.kwargs["from_date"] is None


async def test_past_aware_to_date_is_left_alone(client, fake_app):
    fake_app.accounts.history_transactions.return_value = {"transactions": []}
    await client.call_tool("cap_account_history_transactions", {"to_date": "2026-11-02T00:00:00+02:00"})
    kw = fake_app.accounts.history_transactions.call_args.kwargs
    assert kw["to_date"] == "2026-11-02T00:00:00+02:00"


# ---- 3: amend refuses a level together with a distance ----------------------------------

_SAME_SIDE = [
    ({"stop_level": 1.0, "stop_distance": 2.0}, "stop_level cannot be combined with stop_distance; give only one."),
    ({"profit_level": 1.0, "profit_distance": 2.0},
     "profit_level cannot be combined with profit_distance; give only one."),
    ({"stop_level": 1.0, "stop_distance": 2.0, "profit_level": 3.0, "profit_distance": 4.0},
     "stop_level cannot be combined with stop_distance; give only one. "
     "profit_level cannot be combined with profit_distance; give only one."),
]  # fmt: skip


@pytest.mark.parametrize("tool", ["cap_trade_positions_amend", "cap_trade_orders_amend"])
@pytest.mark.parametrize("args,sentence", _SAME_SIDE)
async def test_amend_level_with_distance_is_refused(client, fake_app, tool, args, sentence):
    with pytest.raises(ToolError) as exc:
        await client.call_tool(tool, {"deal_id": "d1", "confirm": True, **args})
    assert str(exc.value) == f"INVALID_REQUEST: {sentence}"
    fake_app.session.ensure_logged_in.assert_not_awaited()
    assert fake_app.trading.mock_calls == []


@pytest.mark.parametrize(
    "args",
    [{"stop_level": 1.0, "profit_distance": 2.0}, {"stop_distance": 1.0, "profit_level": 2.0}],
)
async def test_amend_levels_and_distances_on_different_sides_pass(client, fake_app, args):
    fake_app.trading.amend_position.return_value = {"dealReference": "o_1"}
    await client.call_tool("cap_trade_positions_amend", {"deal_id": "d1", "confirm": True, **args})
    fake_app.trading.amend_position.assert_awaited_once()


# ---- 4: the open-position limit at preview ----------------------------------------------


def _preview(checks=None, passed=True):
    stored = {"n": 0}

    async def preview(request):
        stored["n"] += 1
        return SimpleNamespace(
            preview_id="pv", normalized_request={"epic": request.epic}, all_checks_passed=passed,
            estimated_entry=None, estimated_risk_notes=None, created_at=datetime.now(UTC),
            suggested_size=None,
            checks=[
                SimpleNamespace(model_dump=lambda c=c: dict(c))
                for c in (checks if checks is not None else [{"check": "size", "passed": True, "message": "ok"}])
            ],
        )  # fmt: skip

    preview.stored = stored
    return preview


async def _preview_position(client):
    return (
        await client.call_tool(
            "cap_trade_preview_position", {"epic": "GOLD", "direction": "BUY", "size": 1}
        )
    ).data


async def test_open_positions_below_the_limit_pass(client, fake_app):
    fake_app.trading.preview_position = _preview()
    fake_app.trading.list_positions.return_value = {"positions": [{}, {}]}
    data = await _preview_position(client)
    assert data["checks"][-1] == {
        "check": "max_open_positions", "passed": True, "message": "Open positions: 2 of 3 allowed.",
    }  # fmt: skip
    assert data["all_checks_passed"] is True


async def test_open_positions_at_the_limit_fail_the_preview(client, fake_app):
    fake_app.trading.preview_position = _preview()
    fake_app.trading.list_positions.return_value = {"positions": [{}, {}, {}]}
    data = await _preview_position(client)
    last = data["checks"][-1]
    assert last["check"] == "max_open_positions" and last["passed"] is False
    assert last["message"].startswith(
        "Open position limit reached (3/3). Close a position or raise CAP_MAX_OPEN_POSITIONS."
    )
    assert data["all_checks_passed"] is False


async def test_open_position_check_does_not_override_an_sdk_failure(client, fake_app):
    fake_app.trading.preview_position = _preview(
        [{"check": "trading_enabled", "passed": False, "message": "Trading is disabled"}], passed=False
    )
    fake_app.trading.list_positions.return_value = {"positions": []}
    data = await _preview_position(client)
    assert data["all_checks_passed"] is False


@pytest.mark.parametrize("broken", ["raises", "no_list", "not_a_dict"])
async def test_unreadable_positions_do_not_fail_the_preview(client, fake_app, broken):
    fake_app.trading.preview_position = _preview()
    if broken == "raises":
        fake_app.trading.list_positions.side_effect = RuntimeError("down")
    elif broken == "no_list":
        fake_app.trading.list_positions.return_value = {"positions": None}
    else:
        fake_app.trading.list_positions.return_value = "oops"
    data = await _preview_position(client)
    last = data["checks"][-1]
    assert last["check"] == "max_open_positions" and last["passed"] is True
    assert "not checked" in last["message"] and "3" in last["message"]
    assert data["all_checks_passed"] is True


async def test_positions_are_not_read_when_the_sdk_already_failed_the_preview(client, fake_app):
    fake_app.trading.preview_position = _preview(
        [{"check": "trading_enabled", "passed": False, "message": "Trading is disabled"}], passed=False
    )
    data = await _preview_position(client)
    fake_app.trading.list_positions.assert_not_awaited()
    assert data["all_checks_passed"] is False
    assert all(c["check"] != "max_open_positions" for c in data["checks"])


@pytest.mark.parametrize(("bundle", "env"), [(True, "demo"), (True, "live"), (False, "live")])
async def test_failed_open_position_check_gets_the_hint(client, fake_app, monkeypatch, bundle, env):
    from capital_mcp.shaping import BUNDLE_MARKER

    if bundle:
        monkeypatch.setenv(BUNDLE_MARKER, "1")
    fake_app.config.cap_env = SimpleNamespace(value=env)
    fake_app.trading.preview_position = _preview()
    fake_app.trading.list_positions.return_value = {"positions": [{}, {}, {}]}
    message = (await _preview_position(client))["checks"][-1]["message"]
    assert ('change "Max open positions" in the extension\'s settings.' in message) is bundle
    assert ("real-money account" in message) is (env == "live")


async def test_working_order_preview_has_no_open_position_check(client, fake_app):
    fake_app.trading.preview_working_order = _preview()
    data = (
        await client.call_tool(
            "cap_trade_preview_working_order",
            {"epic": "GOLD", "direction": "BUY", "type": "LIMIT", "level": 1.0, "size": 1},
        )
    ).data
    assert all(c["check"] != "max_open_positions" for c in data["checks"])
    fake_app.trading.list_positions.assert_not_awaited()


# ---- 5: prompts name a non-numeric argument ---------------------------------------------


@pytest.mark.parametrize(
    "prompt,args,name",
    [
        ("live_price_monitor", {"epics": "GOLD", "duration_minutes": "abc"}, "duration_minutes"),
        ("live_portfolio_monitor", {"alert_pnl_threshold": "lots"}, "alert_pnl_threshold"),
        ("market_scan", {"lookback_periods": "x"}, "lookback_periods"),
        ("trade_proposal", {"epic": "GOLD", "direction": "BUY", "risk_percent": "abc"}, "risk_percent"),
    ],
)  # fmt: skip
async def test_non_numeric_prompt_argument_names_the_argument(client, prompt, args, name):
    from mcp import MCPError

    with pytest.raises(MCPError) as exc:
        await client.get_prompt(prompt, args)
    assert re.search(
        rf"INVALID_REQUEST: {name} must be a number, for example \d+\.$", str(exc.value)
    )
    assert "pydantic" not in str(exc.value) and "JSON" not in str(exc.value)


@pytest.mark.parametrize(
    ("prompt", "args", "example"),
    [
        ("live_price_monitor", {"epics": "GOLD", "duration_minutes": "abc"}, "30"),
        ("trade_proposal", {"epic": "GOLD", "direction": "BUY", "risk_percent": "abc"}, "1"),
        ("market_scan", {"lookback_periods": "x"}, "100"),
        ("live_portfolio_monitor", {"alert_pnl_threshold": "lots"}, "100"),
    ],
)
async def test_prompt_number_example_fits_the_argument(client, prompt, args, example):
    from mcp import MCPError

    with pytest.raises(MCPError) as exc:
        await client.get_prompt(prompt, args)
    assert str(exc.value).endswith(f"must be a number, for example {example}.")


async def test_numeric_prompt_arguments_still_work(client):
    result = await client.get_prompt("market_scan", {"lookback_periods": "12", "watchlist_id": "w"})
    assert "12 periods" in result.messages[0].content.text


# ---- 6: plain decimals, capitals, market_scan maximum -----------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Size 0.0001 exceeds the limit of 5e-05 set by X.", "Size 0.0001 exceeds the limit of 0.00005 set by X."),
        ("limit 1.5E-07 and 2e-5.", "limit 0.00000015 and 0.00002."),
        ("Size 1e+20 stays", "Size 1e+20 stays"),
        ("order id abc5e-05d stays", "order id abc5e-05d stays"),
        ("no numbers", "no numbers"),
        ("Size 1e-30 ok", "Size 0.000000000000000000000000000001 ok"),
        ("Size 1e-31 stays", "Size 1e-31 stays"),
        ("Size 1e-999999999 stays", "Size 1e-999999999 stays"),
        ("Size 1e-100 stays", "Size 1e-100 stays"),
        ("below -5e-05 and 1e-7", "below -0.00005 and 0.0000001"),
        ("100000.0 and 7", "100000.0 and 7"),
    ],
)  # fmt: skip
async def test_plain_decimals(text, expected):
    from capital_mcp.shaping import plain_decimals

    assert plain_decimals(text) == expected


async def test_preview_check_messages_use_plain_decimals(client, fake_app):
    fake_app.trading.preview_position = _preview(
        [{"check": "max_position_size", "passed": False,
          "message": "Size 0.0001 exceeds the limit of 5e-05 set by CAP_MAX_POSITION_SIZE."}],
        passed=False,
    )  # fmt: skip
    fake_app.trading.list_positions.return_value = {"positions": []}
    data = await _preview_position(client)
    assert "0.00005" in data["checks"][0]["message"] and "e-05" not in data["checks"][0]["message"]


async def test_sdk_error_messages_use_plain_decimals(client, fake_app):
    from capital_cli.core.errors import RiskLimitError

    fake_app.trading.execute_position.side_effect = RiskLimitError(
        "Size 0.0001 exceeds the limit of 5e-05 set by CAP_MAX_POSITION_SIZE."
    )
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "p", "confirm": True})
    assert "limit of 0.00005 set by" in str(exc.value) and "e-05" not in str(exc.value)


@pytest.mark.parametrize("value", [1001, 5000, 0, -3])
async def test_market_scan_refuses_a_lookback_outside_its_range(client, value):
    result = await client.get_prompt(
        "market_scan", {"watchlist_id": "w", "lookback_periods": str(value)}
    )
    text = result.messages[0].content.text
    assert "lookback_periods must be between 1 and 1000." in text
    assert "cap_market_prices" not in text
    assert "not financial advice" in text


@pytest.mark.parametrize("value", [1, 1000])
async def test_market_scan_accepts_the_range_ends(client, value):
    result = await client.get_prompt(
        "market_scan", {"watchlist_id": "w", "lookback_periods": str(value)}
    )
    assert f"max={value}" in result.messages[0].content.text


async def test_plain_decimals_is_fast_on_a_huge_exponent():
    import time

    from capital_mcp.shaping import plain_decimals

    start = time.perf_counter()
    text = "x 1e-999999999 " * 50
    assert plain_decimals(text) == text
    assert time.perf_counter() - start < 0.5
