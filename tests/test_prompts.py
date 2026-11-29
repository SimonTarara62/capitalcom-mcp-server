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

FOOTER = "_Capital.com MCP — demo account recommended; this is not financial advice._"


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
