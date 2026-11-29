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
