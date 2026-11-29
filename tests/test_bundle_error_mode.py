"""A bundle install-form problem: every tool call and resource reports it; nothing runs.

mcpb/server.py sets CAPITALCOM_MCP_BUNDLE_ERROR (with the bundle marker) instead of exiting,
so the client shows the problem rather than "connection closed".
"""

import json

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

import capital_mcp.server as server
from capital_mcp.shaping import BUNDLE_ERROR, BUNDLE_MARKER, bundle_error

PROBLEM = 'Bundle setting "Max orders per day" must be a positive whole number.'
EXPECTED = (
    f"{PROBLEM} Change it in the extension's settings, then restart the extension."
)


@pytest.fixture
def broken_bundle(monkeypatch):
    monkeypatch.setenv(BUNDLE_MARKER, "1")
    monkeypatch.setenv(BUNDLE_ERROR, PROBLEM)

    def no_app():
        raise AssertionError("the app (and so the broker) must not be touched")

    monkeypatch.setattr(server, "get_app", no_app)
    monkeypatch.setattr(server, "_risk_engine", no_app)


def _dummy(spec):
    kind = spec.get("type")
    if "enum" in spec:
        return spec["enum"][0]
    if kind == "array":
        return ["GOLD"]
    if kind == "object":
        return {"GOLD": {"level": 1, "direction": "ABOVE"}}
    if kind in ("number", "integer"):
        return 1
    if kind == "boolean":
        return True
    return "x"


def _arguments(tool):
    schema = tool.input_schema or {}
    props = schema.get("properties", {})
    return {name: _dummy(props[name]) for name in schema.get("required", [])}


async def test_every_tool_call_is_refused_with_the_form_problem(broken_bundle):
    async with Client(server.mcp) as c:
        tools = await c.list_tools()  # listing still works
        assert len(tools) == 42
        for tool in tools:
            for arguments in (_arguments(tool), {}):
                with pytest.raises(ToolError) as exc:
                    await c.call_tool(tool.name, arguments)
                assert str(exc.value) == f"CONFIG_INVALID: {EXPECTED}", tool.name


async def test_the_refusal_carries_no_raw_value(monkeypatch):
    monkeypatch.setattr(server, "get_app", lambda: (_ for _ in ()).throw(AssertionError()))
    # The start script never puts a raw value in the text; the server only echoes that text.
    monkeypatch.setenv(BUNDLE_MARKER, "1")
    monkeypatch.setenv(BUNDLE_ERROR, 'Bundle setting "Max open positions" must be a positive whole number.')
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError) as exc:
            await c.call_tool("cap_trade_execute_position", {"preview_id": "s3cretpasteD", "confirm": True})
    assert "s3cretpasteD" not in str(exc.value)


@pytest.mark.parametrize(
    "uri", ["cap://status", "cap://risk-policy", "cap://allowed-epics", "cap://market-cache/GOLD"]
)
async def test_resources_return_the_problem_as_data(broken_bundle, uri):
    async with Client(server.mcp) as c:
        contents = await c.read_resource(uri)
    assert json.loads(contents[0].text) == {"error": "CONFIG_INVALID", "message": EXPECTED}


async def test_no_broker_call_is_made(client, fake_app, monkeypatch):
    monkeypatch.setenv(BUNDLE_MARKER, "1")
    monkeypatch.setenv(BUNDLE_ERROR, PROBLEM)
    for tool, args in (
        ("cap_session_login", {}),
        ("cap_trade_execute_position", {"preview_id": "p", "confirm": True}),
        ("cap_trade_orders_amend", {"deal_id": "o1", "level": 1.0, "confirm": True}),
        ("cap_stream_prices", {"epics": ["GOLD"], "duration_s": 1}),
    ):
        with pytest.raises(ToolError, match="^CONFIG_INVALID: "):
            await client.call_tool(tool, args)
    fake_app.session.login.assert_not_awaited()
    fake_app.session.ensure_logged_in.assert_not_awaited()
    for service in (fake_app.trading, fake_app.markets, fake_app.accounts, fake_app.watchlists):
        assert service.mock_calls == []
    assert fake_app.stream.mock_calls == []


@pytest.mark.parametrize(
    "env",
    [{BUNDLE_ERROR: PROBLEM},  # outside the bundle: ignored, never entered by accident
     {BUNDLE_MARKER: "0", BUNDLE_ERROR: PROBLEM},
     {BUNDLE_MARKER: "1", BUNDLE_ERROR: "  "},
     {BUNDLE_MARKER: "1"}],
)  # fmt: skip
def test_the_mode_needs_the_bundle_marker_and_a_problem(env):
    assert bundle_error(env) is None


def test_the_message_ends_with_what_to_do():
    assert bundle_error({BUNDLE_MARKER: "1", BUNDLE_ERROR: "No full stop"}) == (
        "No full stop. Change it in the extension's settings, then restart the extension."
    )


def test_a_problem_carrying_its_own_advice_gets_no_form_advice():
    problem = "The bundle state directory /x is a symbolic link; refusing it. " \
        "Fix the folder, then restart the extension."
    assert bundle_error({BUNDLE_MARKER: "1", BUNDLE_ERROR: problem}) == problem


async def test_outside_error_mode_tools_run_as_before(client, fake_app):
    fake_app.trading.list_positions.return_value = {"positions": []}
    assert (await client.call_tool("cap_trade_positions_list", {})).data == {"positions": []}
