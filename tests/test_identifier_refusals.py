"""A crafted identifier never reaches the broker; a normal one does, as one path segment.

The SDK (0.8.2) refuses a value that cannot be one segment of a path before anything is sent,
and encodes ``?`` and ``#``. The real SDK services run behind a fake broker that records every
request and answers any route with an empty JSON body, so the test can say exactly what was
(not) sent. Only the broker (HTTP) is faked. A changing request for another account than the
active one is refused with PREVIEW_ACCOUNT_MISMATCH and says nothing about processing.
"""

from types import SimpleNamespace
from urllib.parse import quote

import httpx
import pytest
from capital_cli.core.config import Config, reset_config, set_config
from capital_cli.core.http_client import CapitalClient
from capital_cli.core.models import SessionTokens
from capital_cli.core.rate_limit import reset_rate_limiter
from capital_cli.core.risk import RiskEngine, reset_risk_engine
from capital_cli.services import confirmations, markets, trading, watchlists
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio

CRED = {
    "cap_api_key": "key-secret-1",
    "cap_identifier": "id-secret-2",
    "cap_api_password": "pw-secret-3",
}
POSITION_ID = "00012345-0001-54c4-0000-000080560043"

# Refused by the SDK (INVALID_REQUEST) before anything is sent.
REFUSED = ["../positions/D1", "..", " .. ", "%2e%2e%2Fsession", "a\\b", "A" * 1001, ""]
# Not refused: encoded as one segment, so no query and nothing is cut off.
ENCODED = ["A?x=1", "A#b"]


# The working orders the broker lists: one for each value that is let through (orders_amend
# reads the order before it changes it).
_ORDERS = {
    "workingOrders": [
        {
            "workingOrderData": {
                "dealId": deal_id,
                "orderLevel": 100.0,
                "timeInForce": "GOOD_TILL_CANCELLED",
            }
        }
        for deal_id in ("A?x=1", "A#b")
    ]
}


class _Broker:
    """Records every request (method, raw path; its query apart) and answers 200 with {}."""

    def __init__(self):
        self.requests: list[tuple[str, str]] = []  # method, path without the query
        self.queries: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.raw_path.decode().split("?")[0]))
        self.queries.append(request.url.query.decode())
        if request.method == "GET" and request.url.path == "/workingorders":
            return httpx.Response(200, json=_ORDERS)
        return httpx.Response(200, json={})

    def client(self) -> CapitalClient:
        client = CapitalClient()
        client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(self.handler), base_url="https://broker.test"
        )
        client.session_tokens = SessionTokens(cst="cst-1", x_security_token="xst-1")
        return client


async def _noop(*a, **kw):
    return None


def _wire(monkeypatch, fake_app, allow_trading):
    set_config(
        Config(_env_file=None, **CRED, cap_allow_trading=allow_trading, cap_allowed_epics="ALL")
    )
    reset_risk_engine()
    reset_rate_limiter()
    engine = RiskEngine()
    broker = _Broker()
    http = broker.client()
    sm = SimpleNamespace(account_id="TEST123", ensure_logged_in=_noop)
    for module in (markets, watchlists, trading, confirmations):
        monkeypatch.setattr(module, "get_client", lambda: http)
    for module in (markets, watchlists, trading):
        monkeypatch.setattr(module, "get_session_manager", lambda: sm)
    for module in (watchlists, trading):
        monkeypatch.setattr(module, "get_risk_engine", lambda: engine)
    fake_app.markets = markets.MarketService()
    fake_app.watchlists = watchlists.WatchlistService()
    fake_app.trading = trading.TradingService()
    fake_app.risk_engine = engine
    return broker


@pytest.fixture(params=[False, True], ids=["trading-off", "trading-on"])
def trading_on(request):
    yield request.param
    reset_config()
    reset_risk_engine()
    reset_rate_limiter()


@pytest.fixture
def broker(monkeypatch, fake_app, trading_on):
    return _wire(monkeypatch, fake_app, trading_on)


# name: (tool, arguments for a value, the request that carries the value: (method, path
# before the value), whether trading must be on for that request to be sent)
_C = {"confirm": True}
CASES = {
    "market_get": ("cap_market_get", lambda v: {"epic": v}, ("GET", "/markets/"), False),
    "market_navigation_node": (
        "cap_market_navigation_node",
        lambda v: {"node_id": v},
        ("GET", "/marketnavigation/"),
        False,
    ),
    "market_sentiment": (
        "cap_market_sentiment",
        lambda v: {"market_id": v},
        ("GET", "/clientsentiment/"),
        False,
    ),
    "market_prices": ("cap_market_prices", lambda v: {"epic": v}, ("GET", "/prices/"), False),
    "positions_get": (
        "cap_trade_positions_get",
        lambda v: {"deal_id": v},
        ("GET", "/positions/"),
        False,
    ),
    "confirm_get": (
        "cap_trade_confirm_get",
        lambda v: {"deal_reference": v},
        ("GET", "/confirms/"),
        False,
    ),
    "confirm_wait": (
        "cap_trade_confirm_wait",
        lambda v: {"deal_reference": v, "timeout_s": 1.0},
        ("GET", "/confirms/"),
        False,
    ),
    "positions_close": (
        "cap_trade_positions_close",
        lambda v: {"deal_id": v, **_C, "wait_for_confirm": False},
        ("DELETE", "/positions/"),
        True,
    ),
    "orders_cancel": (
        "cap_trade_orders_cancel",
        lambda v: {"deal_id": v, **_C, "wait_for_confirm": False},
        ("DELETE", "/workingorders/"),
        True,
    ),
    "positions_amend": (
        "cap_trade_positions_amend",
        lambda v: {"deal_id": v, "stop_level": 90.0, **_C, "wait_for_confirm": False},
        ("GET", "/positions/"),
        True,
    ),
    "orders_amend": (
        "cap_trade_orders_amend",
        lambda v: {"deal_id": v, "level": 101.0, **_C, "wait_for_confirm": False},
        ("PUT", "/workingorders/"),
        True,
    ),
    "watchlists_get": (
        "cap_watchlists_get",
        lambda v: {"watchlist_id": v},
        ("GET", "/watchlists/"),
        False,
    ),
    "watchlists_delete": (
        "cap_watchlists_delete",
        lambda v: {"watchlist_id": v, **_C},
        ("DELETE", "/watchlists/"),
        False,
    ),
    "watchlists_add_market_id": (
        "cap_watchlists_add_market",
        lambda v: {"watchlist_id": v, "epic": "GOLD", **_C},
        ("PUT", "/watchlists/"),
        False,
    ),
    "watchlists_remove_market_id": (
        "cap_watchlists_remove_market",
        lambda v: {"watchlist_id": v, "epic": "GOLD", **_C},
        ("DELETE", "/watchlists/"),
        False,
    ),
    "watchlists_remove_market_epic": (
        "cap_watchlists_remove_market",
        lambda v: {"watchlist_id": "W1", "epic": v, **_C},
        ("DELETE", "/watchlists/W1/"),
        False,
    ),
    "fetch": ("fetch", lambda v: {"id": v}, ("GET", "/markets/"), False),
}
IDS = list(CASES)
# EPIC parameters are upper-cased by the tool before use.
UPPER_CASED = {"market_get", "market_prices", "watchlists_remove_market_epic", "fetch"}
# What follows the identifier in the path of the request that carries it.
SUFFIX = {"watchlists_remove_market_id": "/GOLD"}
# A read of a fixed route (no identifier in it) the tool makes before the SDK refuses.
FIXED_READS = {"orders_amend": [("GET", "/workingorders")]}


async def _call(client, tool, args):
    try:
        await client.call_tool(tool, args)
    except ToolError as exc:
        return str(exc)
    return None


@pytest.mark.parametrize("value", REFUSED, ids=lambda v: repr(v)[:20])
@pytest.mark.parametrize("case", IDS)
async def test_a_crafted_identifier_is_refused_and_nothing_is_sent(
    client, broker, trading_on, case, value
):
    tool, build, _, needs_trading = CASES[case]
    text = await _call(client, tool, build(value))
    assert text is not None, "the tool accepted a crafted identifier"
    assert [r for r in broker.requests if r not in FIXED_READS.get(case, [])] == []
    assert text.startswith("INVALID_REQUEST: ") or (
        needs_trading and not trading_on and text.startswith("TRADING_DISABLED: ")
    ), text


@pytest.mark.parametrize("value", ENCODED)
@pytest.mark.parametrize("case", IDS)
async def test_a_question_mark_or_hash_is_encoded_into_one_path_segment(
    client, broker, trading_on, case, value
):
    tool, build, (method, prefix), needs_trading = CASES[case]
    await _call(client, tool, build(value))
    if needs_trading and not trading_on:
        assert broker.requests == []
        return
    sent = value.upper() if case in UPPER_CASED else value
    expected = (method, prefix + quote(sent, safe="") + SUFFIX.get(case, ""))
    assert expected in broker.requests
    assert all("#" not in path for _, path in broker.requests)
    assert not any("x=1" in query or "A#" in query for query in broker.queries)


PREVIEWS = {
    "cap_trade_preview_position": {"direction": "BUY", "size": 1.0},
    "cap_trade_preview_working_order": {
        "direction": "BUY",
        "size": 1.0,
        "level": 10.0,
        "type": "LIMIT",
    },
}


@pytest.mark.parametrize("value", REFUSED, ids=lambda v: repr(v)[:20])
@pytest.mark.parametrize("tool", list(PREVIEWS))
async def test_a_crafted_epic_is_refused_by_a_preview_and_nothing_is_sent(
    client, broker, tool, value
):
    text = await _call(client, tool, {"epic": value, **PREVIEWS[tool]})
    assert text is not None and text.startswith("INVALID_REQUEST: "), text
    assert broker.requests == []


async def _read(client, uri):
    try:
        await client.read_resource(uri)
    except Exception as exc:  # noqa: BLE001 - FastMCP's MCPError; the text is what is asserted
        return str(exc)
    return None


@pytest.mark.parametrize(
    "value",
    ["..", "../positions/D1", "%2e%2e%2Fsession", "%2e%2e", "..%2Fx"],
)
async def test_the_market_cache_resource_does_not_match_a_path_like_epic(client, broker, value):
    """The URI is normalised or does not fit the template: the tool code is not reached."""
    text = await _read(client, f"cap://market-cache/{value}")
    assert text is not None and text.startswith("Resource not found"), text
    assert broker.requests == []


async def test_the_market_cache_resource_refuses_an_encoded_backslash_in_the_sdk(client, broker):
    text = await _read(client, "cap://market-cache/a%5Cb")
    assert text is not None and "epic must not contain a slash or backslash" in text
    assert broker.requests == []


@pytest.mark.parametrize("value", ["A?x=1", "A#b"])
async def test_the_market_cache_resource_cuts_a_query_or_fragment_off_as_the_uri_does(
    client, broker, value
):
    """In a URI, ? and # start the query / fragment: the epic is `A`, one path segment."""
    assert await _read(client, f"cap://market-cache/{value}") is None
    assert broker.requests == [("GET", "/markets/A")]


async def test_the_epic_of_a_watchlist_add_goes_into_the_body_not_the_path(client, broker):
    await client.call_tool(
        "cap_watchlists_add_market",
        {"watchlist_id": "W1", "epic": "../positions/D1", "confirm": True},
    )
    assert broker.requests == [("PUT", "/watchlists/W1")]


async def test_a_normal_epic_is_sent_as_it_is(client, broker):
    await client.call_tool("cap_market_get", {"epic": "BRK.B"})
    assert broker.requests == [("GET", "/markets/BRK.B")]


async def test_a_normal_position_id_is_sent_as_it_is(client, broker):
    await client.call_tool("cap_trade_positions_get", {"deal_id": POSITION_ID})
    assert broker.requests == [("GET", f"/positions/{POSITION_ID}")]


async def test_watchlist_delete_with_a_path_in_the_id_sends_nothing_with_trading_off(
    client, monkeypatch, fake_app
):
    """The reported problem: SDK 0.8.1 sent DELETE /positions/D1 for this."""
    broker = _wire(monkeypatch, fake_app, False)
    try:
        text = await _call(
            client, "cap_watchlists_delete", {"watchlist_id": "../positions/D1", "confirm": True}
        )
    finally:
        reset_config()
        reset_risk_engine()
        reset_rate_limiter()
    assert text is not None and text.startswith("INVALID_REQUEST: ")
    assert broker.requests == []


async def test_a_changed_account_refuses_a_close_and_says_nothing_about_processing(
    client, monkeypatch, fake_app
):
    from capital_cli.core.errors import AccountChangedError  # new in SDK 0.8.2

    async def _changed(*a, **kw):
        raise AccountChangedError("ACC1", "ACC2")

    monkeypatch.setattr(fake_app.trading, "close_position", _changed)
    text = await _call(client, "cap_trade_positions_close", {"deal_id": "d1", "confirm": True})
    assert text is not None and text.startswith("PREVIEW_ACCOUNT_MISMATCH: ")
    assert "PROCESSED" not in text
    assert "may have" not in text
