import json
import re

import pytest

pytestmark = pytest.mark.asyncio


async def test_prompts_registered(client):
    prompts = await client.list_prompts()
    names = {p.name for p in prompts}
    assert {"market_scan", "trade_proposal", "execute_trade", "position_review"} <= names


async def test_trade_proposal_renders(client):
    result = await client.get_prompt("trade_proposal", {"epic": "GOLD", "direction": "BUY"})
    text = result.messages[0].content.text
    assert "GOLD" in text


PROMPT_NAMES = [
    "market_scan",
    "trade_proposal",
    "execute_trade",
    "position_review",
    "live_price_monitor",
    "real_time_alerts",
    "live_portfolio_monitor",
]

TRADE_PROMPTS = ["trade_proposal", "execute_trade", "position_review"]

FOOTER = "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"


async def test_trade_proposal_error_branch_has_footer(client):
    result = await client.get_prompt("trade_proposal", {"epic": "BTCUSD", "direction": "INVALID"})
    text = result.messages[0].content.text
    assert "Invalid direction" in text
    assert FOOTER in text


@pytest.mark.parametrize("name", PROMPT_NAMES)
async def test_prompt_renders_with_footer(client, name):
    args = {}
    if name == "trade_proposal":
        args = {"epic": "BTCUSD"}
    result = await client.get_prompt(name, args)
    text = result.messages[0].content.text
    assert isinstance(text, str) and text.strip()
    assert FOOTER in text, f"{name} is missing the standard footer"


@pytest.mark.parametrize("name", TRADE_PROMPTS)
async def test_trade_prompts_mention_two_phase(client, name):
    args = {"epic": "BTCUSD"} if name == "trade_proposal" else {}
    result = await client.get_prompt(name, args)
    text = result.messages[0].content.text.lower()
    assert "two-phase" in text or "preview" in text


async def test_execute_trade_happy_path_mentions_two_phase(client):
    # Non-empty preview_id renders the main branch (no API call), which must carry
    # the explicit two-phase safety reminder.
    result = await client.get_prompt("execute_trade", {"preview_id": "preview-abc123"})
    text = result.messages[0].content.text.lower()
    assert "two-phase" in text
    assert "confirm=true" in text


MONITOR_PROMPTS = [
    ("live_price_monitor", {"epics": ["GOLD"]}),
    ("real_time_alerts", {"alert_config": {"GOLD": 2050.0}}),
    ("live_portfolio_monitor", {}),
]
EMPTY_STATE_PROMPTS = [("live_price_monitor", {}), ("real_time_alerts", {})]


async def _render(client, name, args, minutes):
    result = await client.get_prompt(
        name, {**{k: json.dumps(v) for k, v in args.items()}, "duration_minutes": str(minutes)}
    )
    return result.messages[0].content.text


@pytest.mark.parametrize(("name", "args"), MONITOR_PROMPTS + EMPTY_STATE_PROMPTS)
async def test_monitor_prompts_say_when_limited(client, name, args):
    text = await _render(client, name, args, 30)
    assert "Requested 30 minutes exceeds the 10-minute stream maximum" in text
    assert "limited to 10 minutes" in text
    values = [float(v) for v in re.findall(r"duration_s:\s*([0-9.]+)", text)]
    assert all(v <= 600 for v in values)


@pytest.mark.parametrize(("name", "args"), MONITOR_PROMPTS + EMPTY_STATE_PROMPTS)
async def test_monitor_prompts_no_notice_at_limit(client, name, args):
    text = await _render(client, name, args, 10)
    assert "exceeds" not in text
    values = [float(v) for v in re.findall(r"duration_s:\s*([0-9.]+)", text)]
    assert all(v <= 600 for v in values)


@pytest.mark.parametrize(("name", "args"), MONITOR_PROMPTS)
@pytest.mark.parametrize("minutes", [0, -3, "nan", "inf", "-inf", 0.01])
async def test_monitor_prompts_reject_non_positive_duration(client, name, args, minutes):
    text = await _render(client, name, args, minutes)
    assert "positive" in text
    assert "duration_s:" not in text
    assert FOOTER in text


@pytest.mark.parametrize(("name", "args"), MONITOR_PROMPTS)
async def test_monitor_prompts_default_to_one_minute(client, name, args):
    result = await client.get_prompt(name, {k: json.dumps(v) for k, v in args.items()})
    text = result.messages[0].content.text
    assert "duration_s: 60" in text
    assert "5 minutes" not in text


# --- plain-text arguments and truthful guidance (release 0.9.0) ---------------


async def _text(client, name, args):
    result = await client.get_prompt(name, args)
    return result.messages[0].content.text


@pytest.mark.parametrize(
    "epics",
    ["GOLD, SILVER", '["GOLD","SILVER"]', "gold silver", "GOLD,SILVER,GOLD", " gold ,, silver "],
)
async def test_live_price_monitor_accepts_plain_and_json_epics(client, epics):
    text = await _text(client, "live_price_monitor", {"epics": epics})
    assert "**Monitoring:** GOLD, SILVER\n" in text
    assert '- epics: ["GOLD", "SILVER"]' in text


async def test_live_price_monitor_blank_epics_shows_guidance(client):
    text = await _text(client, "live_price_monitor", {"epics": " , "})
    assert "Select Markets" in text


async def test_live_price_monitor_describes_how_the_stream_returns(client):
    text = await _text(client, "live_price_monitor", {"epics": "GOLD"})
    assert "continuously updating" not in text
    assert "sub-second" not in text
    assert "returns once, when the stream ends, with the last 100 kept ticks" in text


@pytest.mark.parametrize(
    "config",
    ["GOLD:2050, BTCUSD:60000", '{"GOLD": 2050.0, "BTCUSD": 60000}', "gold:2050,btcusd: 60000"],
)
async def test_real_time_alerts_accepts_plain_and_json(client, config):
    text = await _text(client, "real_time_alerts", {"alert_config": config})
    assert "**Configured alerts:** 2 markets" in text
    assert "- GOLD: 2050.0\n" in text
    assert "- BTCUSD: 60000.0\n" in text


@pytest.mark.parametrize(
    ("config", "bad"),
    [
        ("GOLD:abc", "GOLD:abc"),
        ("GOLD", "GOLD"),
        ("GOLD:2050, SILVER:", "SILVER:"),
        ("GOLD:0", "GOLD:0"),
        ("GOLD:-5", "GOLD:-5"),
        ("GOLD:nan", "GOLD:nan"),
        ('{"GOLD": "x"}', "GOLD:x"),
        ('{"GOLD": true}', "GOLD:True"),
    ],
)
async def test_real_time_alerts_bad_entry_is_named_not_dropped(client, config, bad):
    text = await _text(client, "real_time_alerts", {"alert_config": config})
    assert "**Alert Configuration:**" not in text
    assert "duration_s:" not in text
    assert f"`{bad}`" in text
    assert "EPIC:level" in text
    assert FOOTER in text


async def test_real_time_alerts_states_real_auto_close_behaviour(client):
    on = await _text(client, "real_time_alerts", {"alert_config": "GOLD:2050"})
    assert "auto_close: true" in on
    assert "every configured alert has hit" in on and "never closes a position" in on
    off = await _text(
        client, "real_time_alerts", {"alert_config": "GOLD:2050", "auto_stop": "false"}
    )
    assert "auto_close: false" in off
    assert "every qualifying tick" in off
    assert "default is false" in off


async def test_real_time_alerts_empty_state_states_tool_default(client):
    text = await _text(client, "real_time_alerts", {})
    assert "default is false" in text
    assert "GOLD:2050" in text


async def test_execute_trade_lists_every_refusal_and_position_deal_id(client):
    text = await _text(client, "execute_trade", {"preview_id": "p-1"})
    for code in (
        "RISK_LIMIT",
        "CONFIRM_REQUIRED",
        "DRY_RUN_ENABLED",
        "PREVIEW_ALREADY_USED",
        "PREVIEW_CHECKS_FAILED",
        "daily_order_limit",
    ):
        assert code in text, code
    assert "`position_deal_id` (NOT `confirmation.dealId`)" in text
    assert "only when the order opened a new position" in text
    assert "cap_trade_positions_get` with the deal_id" not in text
    assert "all risk controls" not in text
    assert "never suggest turning dry-run off" in text
    assert "TIMEOUT" in text


async def test_trade_proposal_does_not_promise_margin_or_pnl_from_preview(client):
    text = await _text(client, "trade_proposal", {"epic": "GOLD"})
    assert "Margin requirement\n" not in text
    assert "Potential profit/loss" not in text
    assert "Margin Required" not in text
    assert "all_checks_passed" in text
    assert "estimated_entry" in text


async def test_live_portfolio_monitor_reads_pnl_from_the_stream(client):
    text = await _text(client, "live_portfolio_monitor", {})
    assert "cap_stream_portfolio" in text
    assert "current_price" in text and "total_pnl" in text and "`pnl`" in text
    assert "no prices" not in text
    assert "NOT in the stream" not in text
    assert "Recalculates P&L" not in text
    assert "Extract Position EPICs" not in text


async def test_portfolio_prompt_has_no_sdk_revisit_comment():
    import inspect

    import capital_mcp.server as server

    assert "SDK-" + "0.8" not in inspect.getsource(server)


@pytest.mark.parametrize(
    "config",
    [
        "GOLD:2050;SILVER:28",
        "GOLD:2050 SILVER:28",
        "GOLD:2050; SILVER:28",
        "GOLD: 2050, SILVER: 28",
        "GOLD:2050\nSILVER:28",
    ],
)
async def test_alerts_split_on_commas_semicolons_whitespace(client, config):
    text = await _text(client, "real_time_alerts", {"alert_config": config})
    assert "**Configured alerts:** 2 markets" in text
    assert "- GOLD: 2050.0\n" in text and "- SILVER: 28.0\n" in text


@pytest.mark.parametrize(
    ("config", "bad"),
    [
        ("GOLD=2050", "GOLD=2050"),
        ("GOLD:2050:ABOVE", "GOLD:2050:ABOVE"),
        ("A:5:6", "A:5:6"),
        ("GOLD:inf", "GOLD:inf"),
        (":2050", ":2050"),
        ("GOLD:2050 SILVER:abc", "SILVER:abc"),
        ('{"GOLD":', '{"GOLD":'),
        ("GOLD:2050, GOLD:2060", "GOLD:2050 and GOLD:2060"),
        ("GOLD:2050, gold:2060", "GOLD:2050 and gold:2060"),
    ],
)
async def test_alerts_never_guess(client, config, bad):
    text = await _text(client, "real_time_alerts", {"alert_config": config})
    assert "**Alert Configuration:**" not in text
    assert "duration_s:" not in text
    assert bad in text
    assert FOOTER in text


async def test_alerts_more_than_40_refused(client):
    config = ", ".join(f"E{i}:{i + 1}" for i in range(41))
    text = await _text(client, "real_time_alerts", {"alert_config": config})
    assert "maximum is 40" in text
    assert "duration_s:" not in text


async def test_alert_display_keeps_small_levels(client):
    text = await _text(client, "real_time_alerts", {"alert_config": "SHIB:0.000012"})
    assert "- SHIB: 1.2e-05\n" in text
    assert "- SHIB: 0.00" not in text
    assert '"SHIB": {"level": 1.2e-05' in text


async def test_alerts_snippet_is_valid_python_dict(client):
    import ast

    text = await _text(
        client, "real_time_alerts", {"alert_config": "GOLD:2050, SILVER:28, BTCUSD:60000"}
    )
    block = text.split("alerts = ", 1)[1].split("```", 1)[0]
    block = re.sub(r"#.*", "", block)
    parsed = ast.literal_eval(block.strip())
    assert set(parsed) == {"GOLD", "SILVER", "BTCUSD"}
    assert parsed["GOLD"] == {"level": 2050.0, "direction": "ABOVE"}


@pytest.mark.parametrize("epics", ["GOLD:2050", '{"GOLD":', "GOLD 1}", "GOLD=5", '"GOLD"'])
async def test_price_monitor_bad_epic_token_named(client, epics):
    text = await _text(client, "live_price_monitor", {"epics": epics})
    assert "duration_s:" not in text
    assert "not valid EPICs" in text
    assert FOOTER in text


async def test_price_monitor_names_exact_bad_token(client):
    text = await _text(client, "live_price_monitor", {"epics": "GOLD;SILVER GOLD:2050"})
    line = next(ln for ln in text.splitlines() if "not valid EPICs" in ln)
    assert "`GOLD:2050`" in line
    assert "`GOLD`" not in line and "`SILVER`" not in line


async def test_price_monitor_semicolons_and_dots(client):
    text = await _text(client, "live_price_monitor", {"epics": "GOLD;US500 EURUSD.x,gold"})
    assert "**Monitoring:** GOLD, US500, EURUSD.X\n" in text


async def test_price_monitor_more_than_40_refused(client):
    text = await _text(
        client, "live_price_monitor", {"epics": ",".join(f"E{i}" for i in range(41))}
    )
    assert "maximum is 40" in text
    assert "duration_s:" not in text


async def test_position_review_current_price_comes_from_a_tool_that_has_it(client):
    text = await _text(client, "position_review", {})
    assert "cap_trade_positions_get" in text
