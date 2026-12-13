"""SDK 0.8.1: the broker's rate limit (RATE_LIMITED) and the invalid-key login failure."""

import pytest
from capital_cli.core.config import Config, reset_config, set_config
from capital_cli.core.errors import ErrorCode, RateLimitedError, SessionError, UpstreamError
from capital_cli.core.risk import RiskEngine, reset_risk_engine
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio

SENTENCE = "The broker's rate limit was reached. Nothing was sent again; wait before trying again."
# The real SDK 0.8.1 text of a broker 429 as a client receives it from a read tool.
REAL = (
    "RATE_LIMITED: HTTP 429: error.too-many.requests. The broker's rate limit was reached. "
    "Nothing was sent again; wait before trying again."
)
MAYBE_SENT = (
    "The order may have been sent before this error. Do not send it again before checking "
    "cap_trade_positions_list and cap_trade_orders_list."
)
KEY_MESSAGE = (
    "Authentication failed: 401 (error.invalid.api.key). The API key does not exist or is "
    "paused. A rejected key is not checked again for up to a minute, so wait before logging "
    "in again."
)


def _limited() -> RateLimitedError:
    return RateLimitedError(
        "Too many requests: 429", status_code=429, broker_error_code="error.too-many.requests"
    )


async def test_read_tool_reports_rate_limited_with_one_appended_sentence(client, fake_app):
    fake_app.markets.search.side_effect = _limited()
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_search", {"search_term": "gold"})
    assert str(exc.value) == f"RATE_LIMITED: Too many requests: 429. {SENTENCE}"
    assert str(exc.value).count(SENTENCE) == 1


async def test_read_tool_with_the_real_sdk_429_text_says_it_once(client, fake_app):
    from tests.test_execute_sent import _429, real_sdk_error

    fake_app.markets.search.side_effect = await real_sdk_error(_429())
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_search", {"search_term": "gold"})
    assert str(exc.value) == REAL


async def test_execute_position_rate_limited_awaits_the_sdk_once(client, fake_app):
    fake_app.trading.execute_position.side_effect = _limited()
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": "pv-1", "confirm": True})
    # No stored preview to read (fake SDK): an upstream error may have followed the order, so
    # the may-have-been-sent sentence replaces the nothing-was-sent one.
    assert str(exc.value) == (
        f"RATE_LIMITED: Too many requests: 429. The broker's rate limit was reached. {MAYBE_SENT}"
    )
    assert fake_app.trading.execute_position.await_count == 1


async def test_rate_limited_in_the_bundle_keeps_one_sentence_and_no_form_hint(
    client, fake_app, monkeypatch
):
    from capital_mcp.shaping import BUNDLE_MARKER

    monkeypatch.setenv(BUNDLE_MARKER, "1")
    fake_app.markets.search.side_effect = _limited()
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_search", {"search_term": "gold"})
    assert str(exc.value) == f"RATE_LIMITED: Too many requests: 429. {SENTENCE}"


async def test_a_plain_upstream_error_gets_no_rate_limit_sentence(client, fake_app):
    fake_app.markets.search.side_effect = UpstreamError("Bad gateway", status_code=502)
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_search", {"search_term": "gold"})
    assert "rate limit" not in str(exc.value)


async def test_invalid_api_key_login_surfaces_as_auth_failed_with_the_sdk_text(
    client, fake_app, monkeypatch
):
    creds = {
        "CAP_API_KEY": "key-secret-1", "CAP_IDENTIFIER": "id-secret-2", "CAP_API_PASSWORD": "pw-secret-3",
    }  # fmt: skip
    for name, value in creds.items():
        monkeypatch.setenv(name, value)
    fake_app.markets.search.side_effect = SessionError(
        KEY_MESSAGE,
        code=ErrorCode.AUTH_FAILED,
        details={"status_code": 401, "broker_error_code": "error.invalid.api.key"},
    )
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_market_search", {"search_term": "gold"})
    assert str(exc.value) == f"AUTH_FAILED: {KEY_MESSAGE}"
    for value in creds.values():
        assert value not in str(exc.value)


_STREAMS = [
    ("cap_stream_prices", {"epics": ["GOLD"]}, "prices"),
    ("cap_stream_candles", {"epics": ["GOLD"], "resolutions": ["MINUTE"]}, "candles"),
    ("cap_stream_alerts", {"alerts": {"GOLD": {"level": 1.0, "direction": "ABOVE"}}}, "prices"),
    ("cap_stream_portfolio", {}, "portfolio_snapshots"),
]


@pytest.mark.parametrize(("tool", "args", "method"), _STREAMS)
async def test_stream_tools_return_rate_limited_as_data(client, fake_app, tool, args, method):
    def factory(*a, **kw):
        async def gen():
            raise _limited()
            yield  # pragma: no cover

        return gen()

    setattr(fake_app.stream, method, factory)
    result = await client.call_tool(tool, args)
    assert result.data["code"] == "RATE_LIMITED"
    assert "error" in result.data
    assert result.data["message"] == f"Too many requests: 429. {SENTENCE}"


@pytest.mark.parametrize(("tool", "args", "method"), _STREAMS)
async def test_stream_tools_with_the_real_sdk_429_follow_the_read_rule(
    client, fake_app, tool, args, method
):
    from tests.test_execute_sent import _429, real_sdk_error

    error = await real_sdk_error(_429())

    def factory(*a, **kw):
        async def gen():
            raise error
            yield  # pragma: no cover

        return gen()

    setattr(fake_app.stream, method, factory)
    result = await client.call_tool(tool, args)
    assert f"RATE_LIMITED: {result.data['message']}" == REAL


async def test_rate_limited_is_in_the_frozen_list_and_snapshot():
    import json
    import pathlib

    from capital_mcp.error_codes import all_error_codes

    snap = json.loads(
        (pathlib.Path(__file__).parent / "snapshots" / "error_codes.json").read_text()
    )
    assert "RATE_LIMITED" in all_error_codes()
    assert "RATE_LIMITED" in snap


# --- what happens to the preview when execute fails before the order is accepted -------------


@pytest.fixture
def _engine():
    set_config(
        Config(
            _env_file=None, cap_api_key="k", cap_identifier="i", cap_api_password="p",
            cap_allow_trading=True, cap_allowed_epics="ALL",
        )  # fmt: skip
    )
    reset_risk_engine()
    yield RiskEngine()
    reset_config()
    reset_risk_engine()


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (429, {"errorCode": "error.too-many.requests"}, "RATE_LIMITED"),
        (403, {"errorCode": "error.invalid.api.key"}, "AUTH_FAILED"),
    ],
    ids=["RATE_LIMITED", "AUTH_FAILED"],
)
async def test_preview_stays_reusable_after_a_refused_order_post(
    client, fake_app, _engine, monkeypatch, status, body, code
):
    """Default CAP_PREVIEW_REUSE=block: a POST the broker certainly did not accept releases
    the claim, so the same preview can be executed again. Driven through the tool."""
    import httpx

    from tests.test_execute_sent import _Broker, _store, _wire

    broker = _Broker(**{"POST_/positions": httpx.Response(status, json=body)})
    _wire(monkeypatch, fake_app, _engine, broker)
    pid = _store(_engine, False)
    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_trade_execute_position", {"preview_id": pid, "confirm": True})
    assert str(exc.value).startswith(f"{code}: ")
    assert "sent before" not in str(exc.value)
    # Claimable again: no PREVIEW_ALREADY_USED.
    _engine.claim_preview(pid)


async def test_error_reference_quotes_the_final_0_9_1_sentences():
    import pathlib

    from tests.test_execute_sent import MAYBE_SENT as EXEC_MAYBE
    from tests.test_execute_sent import NOT_SENT, PROCESSED, SENT

    root = pathlib.Path(__file__).resolve().parents[1]
    gen = (root / "scripts" / "gen_wiki.py").read_text(encoding="utf-8")
    for sentence in (NOT_SENT, SENT, EXEC_MAYBE, PROCESSED):
        assert sentence in gen, sentence
    assert "Wait before trying again. Read tools" not in gen
