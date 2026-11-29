"""Every tool says what it does and when to use it; every parameter is described.

Descriptions are the only thing a model sees when it picks a tool, so they are
held to a shape here. Adding descriptions must not change anything else in the
input schemas: the last test compares them, with every `description` key
removed, against the frozen 0.7.0 surface.
"""

import json
import pathlib
import re

import pytest

from tests.test_tool_annotations import DESTRUCTIVE

FIXTURE_0_7_0 = pathlib.Path(__file__).parent / "snapshots" / "api_surface_0_7_0.json"

CONFIRM_SENTENCE = (
    "Must be true to perform the action; false (default) refuses with CONFIRM_REQUIRED."
)

# Each pair must name its partner in its description, in both directions.
PAIRS = [
    ("search", "cap_market_search"),
    ("fetch", "cap_market_get"),
    ("cap_session_login", "cap_session_switch_account"),
    ("cap_market_navigation_root", "cap_market_navigation_node"),
    ("cap_trade_preview_position", "cap_trade_execute_position"),
    ("cap_trade_preview_working_order", "cap_trade_execute_working_order"),
    ("cap_trade_confirm_get", "cap_trade_confirm_wait"),
    ("cap_trade_positions_amend", "cap_trade_orders_amend"),
    ("cap_trade_positions_close", "cap_trade_orders_cancel"),
]

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s", re.MULTILINE)


async def _tools(client) -> dict:
    return {t.name: t for t in await client.list_tools()}


def _params(tool) -> dict:
    return (tool.input_schema or {}).get("properties", {})


async def test_42_tools(client):
    assert len(await _tools(client)) == 42


async def test_tool_descriptions_have_the_right_size_and_no_headings(client):
    for name, t in (await _tools(client)).items():
        text = t.description or ""
        assert 80 <= len(text) <= 600, (name, len(text))
        assert not _HEADING.search(text), name


async def test_every_parameter_is_described(client):
    total = described = 0
    for name, t in (await _tools(client)).items():
        for pname, spec in _params(t).items():
            total += 1
            text = spec.get("description")
            assert isinstance(text, str) and text.strip(), (name, pname)
            assert len(text) <= 200, (name, pname, len(text))
            described += 1
    assert total > 0
    assert described == total  # 100% schema description coverage


async def test_confirm_parameters_use_the_exact_sentence(client):
    seen = 0
    for name, t in (await _tools(client)).items():
        spec = _params(t).get("confirm")
        if spec is not None:
            seen += 1
            assert spec.get("description") == CONFIRM_SENTENCE, name
    assert seen == 12


async def test_epic_parameters_point_at_market_search(client):
    for name, t in (await _tools(client)).items():
        if name == "cap_market_search":  # its own `epics` filter cannot point at itself
            continue
        for pname in ("epic", "epics"):
            spec = _params(t).get(pname)
            if spec is not None:
                assert "cap_market_search" in spec["description"], (name, pname)


async def test_preview_tools_say_the_single_use_rule_is_a_default(client):
    tools = await _tools(client)
    previews = [n for n in tools if n.startswith("cap_trade_preview_")]
    assert len(previews) == 2
    for name in previews:
        assert "by default" in tools[name].description, name


async def test_market_id_and_alerts_point_at_market_search(client):
    tools = await _tools(client)
    for tool, pname in (("cap_market_sentiment", "market_id"), ("cap_stream_alerts", "alerts")):
        assert "cap_market_search" in _params(tools[tool])[pname]["description"], (tool, pname)


@pytest.mark.parametrize(("a", "b"), PAIRS)
async def test_pairs_name_each_other(client, a, b):
    tools = await _tools(client)
    assert b in tools[a].description, f"{a} should name {b}"
    assert a in tools[b].description, f"{b} should name {a}"


@pytest.mark.parametrize("name", sorted(DESTRUCTIVE))
async def test_destructive_tools_mention_confirm(client, name):
    tools = await _tools(client)
    assert "confirm=true" in tools[name].description


def _strip_descriptions(node):
    if isinstance(node, dict):
        return {k: _strip_descriptions(v) for k, v in node.items() if k != "description"}
    if isinstance(node, list):
        return [_strip_descriptions(v) for v in node]
    return node


# The only schema changes allowed since 0.7.0 (tightening, 0.9.0): the two enums below.
# Each is {"enum": [...]} added to a parameter that was a plain string.
ALLOWED_ENUM_ADDITIONS = {
    "direction": ["BUY", "SELL"],  # cap_trade_preview_position, cap_trade_preview_working_order
    "type": ["LIMIT", "STOP"],  # cap_trade_preview_working_order only
}
ENUM_TOOLS = {
    "direction": {"cap_trade_preview_position", "cap_trade_preview_working_order"},
    "type": {"cap_trade_preview_working_order"},
}


def _without_allowed_enums(name, schema):
    schema = json.loads(json.dumps(schema))
    for param, values in ALLOWED_ENUM_ADDITIONS.items():
        if name in ENUM_TOOLS[param]:
            spec = schema["properties"][param]
            assert spec.pop("enum") == values, (name, param)
    return schema


async def test_schemas_unchanged_apart_from_descriptions(client):
    frozen = json.loads(FIXTURE_0_7_0.read_text())["tools"]
    live = await _tools(client)
    assert set(live) == set(frozen)
    for name, t in live.items():
        assert _strip_descriptions(_without_allowed_enums(name, t.input_schema)) == (
            _strip_descriptions(frozen[name]["input_schema"])
        ), name
