import json

import pytest

pytestmark = pytest.mark.asyncio


async def test_risk_policy_resource(client, fake_app):
    result = await client.read_resource("cap://risk-policy")
    payload = json.loads(result[0].text)
    assert payload["trading_enabled"] is False
    assert payload["two_phase_execution"] is True
    assert "GOLD" in payload["allowlist"]["epics"]


async def test_allowed_epics_resource(client, fake_app):
    result = await client.read_resource("cap://allowed-epics")
    payload = json.loads(result[0].text)
    assert payload["count"] == 2
    assert payload["mode"] == "SPECIFIC"


async def test_risk_policy_resource_includes_preview_reuse(client, fake_app):
    fake_app.risk_policy.preview_reuse = "allow"
    result = await client.read_resource("cap://risk-policy")
    payload = json.loads(result[0].text)
    assert payload["preview_reuse"] == "allow"
    assert payload["description"] == "All trades require preview -> explicit execution"


_RULES = {
    "minDealSize": {"unit": "POINTS", "value": 0.1},
    "maxDealSize": {"unit": "POINTS", "value": 500},
    "minStepDistance": {"unit": "POINTS", "value": 0.05},
}


@pytest.mark.parametrize("where", ["top", "instrument"])
async def test_market_cache_reports_dealing_rules(client, fake_app, where):
    data = {"instrument": {"name": "Gold"}, "snapshot": {}}
    if where == "top":
        data["dealingRules"] = _RULES
    else:
        data["instrument"]["dealingRules"] = _RULES
    fake_app.markets.get.return_value = data
    result = await client.read_resource("cap://market-cache/GOLD")
    dealing = json.loads(result[0].text)["dealing"]
    assert dealing == {"min_size": 0.1, "max_size": 500, "min_step": 0.05}


@pytest.mark.parametrize(("allowed", "mode"), [(["ALL"], "ALL"), (["GOLD", "SILVER"], "SPECIFIC")])
async def test_status_and_allowed_epics_report_the_same_mode(client, fake_app, allowed, mode):
    fake_app.risk_policy.allowed_epics = allowed
    status = json.loads((await client.read_resource("cap://status"))[0].text)
    epics = json.loads((await client.read_resource("cap://allowed-epics"))[0].text)
    assert status["risk"]["allowlist_mode"] == mode
    assert epics["mode"] == mode


async def _risk_policy(client) -> dict:
    return json.loads((await client.read_resource("cap://risk-policy"))[0].text)


async def test_risk_policy_reports_each_limit_with_its_source(client, fake_app):
    fake_app.risk_policy.max_position_size = 100000.0
    fake_app.risk_policy.limit_sources = {
        **fake_app.risk_policy.limit_sources, "max_orders_per_day": "set"
    }
    payload = await _risk_policy(client)
    assert payload["effective_limits"] == {
        "max_position_size": {"value": 100000.0, "source": "default"},
        "max_working_order_size": {"value": 1.0, "source": "default"},
        "max_open_positions": {"value": 3, "source": "default"},
        "max_orders_per_day": {"value": 20, "source": "set"},
    }
    assert set(payload["limits"]) == set(payload["effective_limits"])  # the old block stays


async def test_risk_policy_reports_environment_streaming_and_preview_lifetime(client, fake_app):
    fake_app.config.cap_ws_enabled = True
    fake_app.config.cap_preview_cache_ttl_s = 90
    payload = await _risk_policy(client)
    assert payload["environment"] == "demo"
    assert payload["streaming_enabled"] is True
    assert payload["preview_ttl_s"] == 90


async def test_risk_policy_counts_todays_orders_from_the_state_file(client):
    from datetime import UTC, datetime, timedelta

    from capital_cli.core.state import get_state_store

    now = datetime.now(UTC)
    store = get_state_store()
    for _ in range(2):
        store.increment_order_count(now.date().isoformat())
    payload = await _risk_policy(client)
    assert payload["orders_today"] == 2
    midnight = datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)
    assert payload["orders_reset_at_utc"] == midnight.isoformat().replace("+00:00", "Z")


async def test_risk_policy_orders_from_another_day_count_as_zero(client):
    from capital_cli.core.state import get_state_store

    get_state_store().increment_order_count("2000-01-01")
    assert (await _risk_policy(client))["orders_today"] == 0


async def test_risk_policy_with_no_state_file_counts_zero(client):
    assert (await _risk_policy(client))["orders_today"] == 0


@pytest.mark.parametrize(
    "content",
    ["[]", '{"order_counter": "x"}', '{"order_counter": {"date": "TODAY", "count": "3"}}'],
)
async def test_risk_policy_stays_readable_with_a_malformed_state_file(client, content):
    from datetime import UTC, datetime

    from capital_cli.core.state import get_state_store

    today = datetime.now(UTC).date().isoformat()
    get_state_store().path.write_text(content.replace("TODAY", today))
    payload = await _risk_policy(client)
    assert payload["orders_today"] is None
    assert payload["effective_limits"]["max_orders_per_day"]["value"] == 20


async def test_risk_policy_stays_readable_with_a_state_file_that_is_no_utf_8(client):
    """A file saved as UTF-16 (a Windows editor): the SDK's read ends with a Python error.

    This is a server that is already running; one started with such a file fails earlier.
    """
    from capital_cli.core.state import get_state_store

    get_state_store().path.write_bytes(b"\xff\xfe{}")
    payload = await _risk_policy(client)
    assert payload["orders_today"] is None
    assert payload["effective_limits"]["max_orders_per_day"]["value"] == 20


async def test_risk_policy_stays_readable_when_the_state_file_cannot_be_opened(client):
    import os

    from capital_cli.core.state import get_state_store

    if os.geteuid() == 0:
        pytest.skip("root reads a file without read permission")
    path = get_state_store().path
    path.write_text('{"order_counter": {"date": "2000-01-01", "count": 1}}')
    path.chmod(0o000)
    try:
        payload = await _risk_policy(client)
    finally:
        path.chmod(0o600)
    assert payload["orders_today"] is None
    assert payload["effective_limits"]["max_orders_per_day"]["value"] == 20
