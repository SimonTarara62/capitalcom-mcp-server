"""Close, cancel, amend and the other changing tools say the right thing once.

The real SDK services, risk engine and HTTP client run against the fake broker of
tests/test_execute_sent.py; only the broker (HTTP) is faked. The failure is put on the request
that changes something (DELETE / PUT), never on the read before it.
"""

import httpx
import pytest
from capital_cli.services import accounts, watchlists
from fastmcp.exceptions import ToolError

from tests.test_execute_sent import (
    LIMITED,
    NOT_SENT,
    PROCESSED,
    SDK_SENTENCE,
    _429,
    _Broker,
    _wire,
    engine,  # noqa: F401 - the fixture, shared with that module
)

pytestmark = pytest.mark.asyncio

_POSITION = {
    "position": {"dealId": "d1", "direction": "BUY", "level": 100.0, "stopLevel": 90.0},
    "market": {"bid": 99.0, "offer": 101.0},
}
_ORDERS = {
    "workingOrders": [
        {
            "workingOrderData": {
                "dealId": "o1",
                "orderLevel": 100.0,
                "timeInForce": "GOOD_TILL_CANCELLED",
            }
        }
    ]
}

# tool, arguments, the changing request, the extra routes its read needs
CASES = {
    "close": (
        "cap_trade_positions_close", {"deal_id": "d1", "confirm": True}, "DELETE /positions/d1", {}
    ),
    "cancel": (
        "cap_trade_orders_cancel", {"deal_id": "o1", "confirm": True}, "DELETE /workingorders/o1", {}
    ),
    "amend_position": (
        "cap_trade_positions_amend",
        {"deal_id": "d1", "stop_level": 91.0, "confirm": True},
        "PUT /positions/d1",
        {"GET /positions/d1": httpx.Response(200, json=_POSITION)},
    ),
    "amend_order": (
        "cap_trade_orders_amend",
        {"deal_id": "o1", "level": 101.0, "confirm": True},
        "PUT /workingorders/o1",
        {"GET /workingorders": httpx.Response(200, json=_ORDERS)},
    ),
}
IDS = list(CASES)


def _setup(client_fixtures, case, answer):
    """A broker whose changing request gives `answer`; returns (tool, args, route, broker)."""
    monkeypatch, fake_app, engine_ = client_fixtures
    tool, args, route, reads = CASES[case]
    broker = _Broker()
    broker.routes.update(reads)
    broker.routes[route] = answer
    _wire(monkeypatch, fake_app, engine_, broker)
    return tool, args, route, broker


async def _error(client, tool, args):
    with pytest.raises(ToolError) as exc:
        await client.call_tool(tool, args)
    return str(exc.value)


@pytest.mark.parametrize("case", IDS)
async def test_a_429_on_the_changing_request_is_a_refusal_that_sent_nothing(
    client, fake_app, engine, monkeypatch, case  # noqa: F811
):
    tool, args, route, broker = _setup((monkeypatch, fake_app, engine), case, _429())
    text = await _error(client, tool, args)
    assert text == f"RATE_LIMITED: {LIMITED} {NOT_SENT}"
    assert broker.count(route) == 1


@pytest.mark.parametrize("case", IDS)
async def test_a_timeout_on_the_changing_request_says_it_may_have_been_processed_once(
    client, fake_app, engine, monkeypatch, case  # noqa: F811
):
    tool, args, route, broker = _setup(
        (monkeypatch, fake_app, engine), case, httpx.ReadTimeout("timed out")
    )
    text = await _error(client, tool, args)
    assert text.startswith("UPSTREAM_ERROR: ")
    assert text.endswith(PROCESSED)
    assert text.count(PROCESSED) == 1
    assert SDK_SENTENCE not in text
    assert broker.count(route) == 1


@pytest.mark.parametrize("case", IDS)
async def test_a_500_on_the_changing_request_says_it_may_have_been_processed_once(
    client, fake_app, engine, monkeypatch, case  # noqa: F811
):
    tool, args, route, broker = _setup(
        (monkeypatch, fake_app, engine), case, httpx.Response(500, json={})
    )
    text = await _error(client, tool, args)
    assert text.startswith("UPSTREAM_ERROR: ")
    assert text.endswith(PROCESSED)
    assert text.count(PROCESSED) == 1
    assert SDK_SENTENCE not in text
    assert broker.count(route) == 1


@pytest.mark.parametrize("case", IDS)
async def test_a_rate_limit_answered_with_a_503_says_it_may_have_been_processed_once(
    client, fake_app, engine, monkeypatch, case  # noqa: F811
):
    """SDK 0.8.3: the broker's rate-limit code on a 5xx is no refusal."""
    answer = httpx.Response(503, json={"errorCode": "error.too-many.requests"})
    tool, args, route, broker = _setup((monkeypatch, fake_app, engine), case, answer)
    text = await _error(client, tool, args)
    assert text.startswith("RATE_LIMITED: HTTP 503")
    assert text.endswith(PROCESSED)
    assert text.count(PROCESSED) == 1
    assert SDK_SENTENCE not in text and NOT_SENT not in text
    assert broker.count(route) == 1


_REDIRECT = httpx.Response(302, headers={"Location": "https://signin.example/login"})


@pytest.mark.parametrize("case", IDS)
async def test_a_redirect_on_the_changing_request_is_an_error_that_may_have_been_processed(
    client, fake_app, engine, monkeypatch, case  # noqa: F811
):
    """SDK 0.8.3: a 3xx (a proxy or sign-in page before the broker) is no result."""
    tool, args, route, broker = _setup((monkeypatch, fake_app, engine), case, _REDIRECT)
    text = await _error(client, tool, args)
    assert text.startswith("UPSTREAM_ERROR: ")
    assert "302" in text and "signin.example" in text
    assert text.endswith(PROCESSED)
    assert text.count(PROCESSED) == 1
    assert SDK_SENTENCE not in text
    assert broker.count(route) == 1


@pytest.mark.parametrize("case", IDS)
async def test_a_429_on_the_confirmation_poll_returns_the_result_unconfirmed(
    client, fake_app, engine, monkeypatch, case  # noqa: F811
):
    tool, args, route, broker = _setup(
        (monkeypatch, fake_app, engine), case, httpx.Response(200, json={"dealReference": "o_1"})
    )
    broker.routes["GET /confirms/o_1"] = _429()
    data = (await client.call_tool(tool, {**args, "timeout_s": 2.0})).data
    assert data["dealReference"] == "o_1"
    assert data["confirmation"]["status"] == "TIMEOUT"
    assert data["confirmation"]["error"]["code"] == "RATE_LIMITED"
    assert "account" in data
    assert broker.count(route) == 1


@pytest.mark.parametrize("case", IDS)
async def test_a_400_on_the_changing_request_keeps_the_sdk_text_without_a_sentence(
    client, fake_app, engine, monkeypatch, case  # noqa: F811
):
    tool, args, route, broker = _setup(
        (monkeypatch, fake_app, engine),
        case,
        httpx.Response(400, json={"errorCode": "error.invalid.stoploss"}),
    )
    text = await _error(client, tool, args)
    assert text.startswith("INVALID_REQUEST: ") or text.startswith("UPSTREAM_ERROR: ")
    assert "error.invalid.stoploss" in text
    assert PROCESSED not in text and SDK_SENTENCE not in text
    assert NOT_SENT not in text
    assert broker.count(route) == 1


def _wire_service(monkeypatch, fake_app, engine_, broker, module, attribute, service):
    """The real SDK `service` of `module` behind the fake broker, as fake_app.`attribute`."""
    http = _wire(monkeypatch, fake_app, engine_, broker)
    monkeypatch.setattr(module, "get_client", lambda: http)
    monkeypatch.setattr(module, "get_risk_engine", lambda: engine_)
    monkeypatch.setattr(module, "get_session_manager", lambda: fake_app.session)
    setattr(fake_app, attribute, service())


async def test_a_timeout_on_a_watchlist_delete_keeps_the_sdk_sentence_once(
    client, fake_app, engine, monkeypatch  # noqa: F811
):
    broker = _Broker()
    broker.routes["DELETE /watchlists/w1"] = httpx.ReadTimeout("timed out")
    _wire_service(
        monkeypatch, fake_app, engine, broker, watchlists, "watchlists", watchlists.WatchlistService
    )
    text = await _error(client, "cap_watchlists_delete", {"watchlist_id": "w1", "confirm": True})
    assert text.startswith("UPSTREAM_ERROR: ")
    assert text.endswith(SDK_SENTENCE) and text.count(SDK_SENTENCE) == 1
    assert PROCESSED not in text
    assert broker.count("DELETE /watchlists/w1") == 1


async def test_a_redirect_on_a_watchlist_delete_is_an_error_and_not_a_deletion(
    client, fake_app, engine, monkeypatch  # noqa: F811
):
    """Before SDK 0.8.3 a 3xx here was reported as "deleted"."""
    broker = _Broker()
    broker.routes["DELETE /watchlists/w1"] = _REDIRECT
    _wire_service(
        monkeypatch, fake_app, engine, broker, watchlists, "watchlists", watchlists.WatchlistService
    )
    text = await _error(client, "cap_watchlists_delete", {"watchlist_id": "w1", "confirm": True})
    assert text.startswith("UPSTREAM_ERROR: ")
    assert "302" in text and "signin.example" in text
    assert text.endswith(SDK_SENTENCE) and text.count(SDK_SENTENCE) == 1
    assert PROCESSED not in text
    assert broker.count("DELETE /watchlists/w1") == 1


async def test_a_timeout_on_a_preferences_change_keeps_the_sdk_sentence_once(
    client, fake_app, engine, monkeypatch  # noqa: F811
):
    broker = _Broker()
    broker.routes["PUT /accounts/preferences"] = httpx.ReadTimeout("timed out")
    _wire_service(
        monkeypatch, fake_app, engine, broker, accounts, "accounts", accounts.AccountService
    )
    text = await _error(
        client, "cap_account_preferences_set", {"hedging_mode": True, "confirm": True}
    )
    assert text.startswith("UPSTREAM_ERROR: ")
    assert text.endswith(SDK_SENTENCE) and text.count(SDK_SENTENCE) == 1
    assert PROCESSED not in text
    assert broker.count("PUT /accounts/preferences") == 1


async def test_the_sdk_sentence_is_said_zero_times_and_ours_once_after_a_setting_hint(
    client, fake_app
):
    """A text that is hinted (it names a setting) and ends with the SDK's sentence.

    The SDK never writes this combination (its sentence comes only with UPSTREAM_ERROR), but the
    hint is appended to the text, so a strip done after it would leave the SDK sentence in the
    middle. The nearest real case is a hinted code that carries the sentence.
    """
    from capital_cli.core.errors import CapitalCLIError, ErrorCode

    fake_app.trading.close_position.side_effect = CapitalCLIError(
        ErrorCode.TRADING_DISABLED, f"Trading is off: set CAP_ALLOW_TRADING=true. {SDK_SENTENCE}"
    )
    text = await _error(client, "cap_trade_positions_close", {"deal_id": "d1", "confirm": True})
    assert SDK_SENTENCE not in text
    assert text.count(PROCESSED) == 1 and text.endswith(PROCESSED)
    assert "CAP_ALLOW_TRADING" in text


async def test_outside_trading_the_sdk_sentence_comes_once_after_a_setting_hint(
    client, fake_app
):
    from capital_cli.core.errors import CapitalCLIError, ErrorCode

    fake_app.watchlists.delete.side_effect = CapitalCLIError(
        ErrorCode.TRADING_DISABLED, f"Trading is off: set CAP_ALLOW_TRADING=true. {SDK_SENTENCE}"
    )
    text = await _error(client, "cap_watchlists_delete", {"watchlist_id": "w1", "confirm": True})
    assert text.endswith(SDK_SENTENCE) and text.count(SDK_SENTENCE) == 1
    assert PROCESSED not in text
    assert "CAP_ALLOW_TRADING" in text
    # the hint sits before the SDK sentence, never after it
    assert text.index("CAP_ALLOW_TRADING") < text.index(SDK_SENTENCE)


async def test_a_rate_limit_that_carries_the_sdk_sentence_ends_with_the_careful_sentence(
    client, fake_app
):
    from capital_cli.core.errors import RateLimitedError

    fake_app.trading.cancel_order.side_effect = RateLimitedError(
        f"HTTP 429: x. The broker's rate limit was reached. {SDK_SENTENCE}", status_code=429
    )
    text = await _error(client, "cap_trade_orders_cancel", {"deal_id": "o1", "confirm": True})
    assert text.startswith("RATE_LIMITED: ")
    assert SDK_SENTENCE not in text
    assert text.endswith(PROCESSED) and text.count(PROCESSED) == 1
    assert NOT_SENT not in text


async def test_outside_trading_a_rate_limit_that_carries_the_sdk_sentence_keeps_it(
    client, fake_app
):
    from capital_cli.core.errors import RateLimitedError

    fake_app.watchlists.delete.side_effect = RateLimitedError(
        f"HTTP 429: x. The broker's rate limit was reached. {SDK_SENTENCE}", status_code=429
    )
    text = await _error(client, "cap_watchlists_delete", {"watchlist_id": "w1", "confirm": True})
    assert text.startswith("RATE_LIMITED: ")
    assert text.endswith(SDK_SENTENCE) and text.count(SDK_SENTENCE) == 1
    assert NOT_SENT not in text and PROCESSED not in text


async def test_a_rate_limit_without_the_sdk_sentence_says_nothing_was_sent_again(
    client, fake_app
):
    from capital_cli.core.errors import RateLimitedError

    fake_app.watchlists.delete.side_effect = RateLimitedError(
        "HTTP 429: x. The broker's rate limit was reached.", status_code=429
    )
    text = await _error(client, "cap_watchlists_delete", {"watchlist_id": "w1", "confirm": True})
    assert text == f"RATE_LIMITED: HTTP 429: x. The broker's rate limit was reached. {NOT_SENT}"
