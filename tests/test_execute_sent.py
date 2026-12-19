"""An error after the order was sent must say so; one before it must not.

The real SDK TradingService, risk engine and HTTP client run against a fake broker
(httpx.MockTransport), so the preview state and every error text are the SDK's own. Only
the broker (HTTP) is faked.
"""

import json as jsonlib
from types import SimpleNamespace

import httpx
import pytest
from capital_cli.core.config import Config, reset_config, set_config
from capital_cli.core.errors import ErrorCode
from capital_cli.core.http_client import CapitalClient
from capital_cli.core.models import PreviewResult, RiskCheck, SessionTokens
from capital_cli.core.rate_limit import reset_rate_limiter
from capital_cli.core.risk import RiskEngine, order_day, reset_risk_engine
from capital_cli.services import confirmations, trading
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio

# The SDK 0.8.2 text of a broker 429, without its trailing "Wait before sending the request
# again." (the server replaces it with the sentence that fits the call).
LIMITED = "HTTP 429: error.too-many.requests. The broker's rate limit was reached."
NOT_SENT = "Nothing was sent again; wait before trying again."
SENT = (
    "The order was sent before this error. Do not send it again; check "
    "cap_trade_positions_list and cap_trade_orders_list."
)
MAYBE_SENT = (
    "The order may have been sent before this error. Do not send it again before checking "
    "cap_trade_positions_list and cap_trade_orders_list."
)
# The SDK's own closing sentence for a request without a clear answer; the server replaces it.
SDK_SENTENCE = (
    "The broker may have processed this request: check the current state before repeating it."
)
PROCESSED = (
    "The request may already have been processed; check cap_trade_positions_list and "
    "cap_trade_orders_list before repeating it."
)
CRED = {"cap_api_key": "key-secret-1", "cap_identifier": "id-secret-2", "cap_api_password": "pw-secret-3"}

TOOLS = {
    False: ("cap_trade_execute_position", "/positions"),
    True: ("cap_trade_execute_working_order", "/workingorders"),
}


def _429():
    return httpx.Response(429, json={"errorCode": "error.too-many.requests"})


class _Broker:
    """Fake broker behind the SDK's real HTTP client.

    Each route answers with a Response, raises an exception, or takes the next item of a list.
    """

    def __init__(self, **routes):
        self.routes = {
            "POST /positions": httpx.Response(200, json={"dealReference": "o_1"}),
            "POST /workingorders": httpx.Response(200, json={"dealReference": "o_1"}),
            "GET /confirms/o_1": httpx.Response(200, json={"dealStatus": "ACCEPTED", "dealId": "d1"}),
            "GET /positions": httpx.Response(200, json={"positions": []}),
        }
        self.routes.update({k.replace("_", " ", 1): v for k, v in routes.items()})
        self.calls: list[str] = []

    def count(self, route):
        return self.calls.count(route)

    def handler(self, request: httpx.Request) -> httpx.Response:
        route = f"{request.method} {request.url.path}"
        self.calls.append(route)
        answer = self.routes[route]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def client(self) -> CapitalClient:
        client = CapitalClient()
        client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(self.handler), base_url="https://broker.test"
        )
        client.session_tokens = SessionTokens(cst="cst-1", x_security_token="xst-1")
        return client


@pytest.fixture
def engine():
    set_config(
        Config(_env_file=None, **CRED, cap_allow_trading=True, cap_allowed_epics="ALL")
    )
    reset_risk_engine()
    reset_rate_limiter()
    yield RiskEngine()
    reset_config()
    reset_risk_engine()
    reset_rate_limiter()


def _wire(monkeypatch, fake_app, engine, broker, sm=None, http=None):
    http = http or broker.client()
    sm = sm or SimpleNamespace(account_id="TEST123", ensure_logged_in=_noop)
    monkeypatch.setattr(trading, "get_client", lambda: http)
    monkeypatch.setattr(confirmations, "get_client", lambda: http)
    monkeypatch.setattr(trading, "get_session_manager", lambda: sm)
    monkeypatch.setattr(trading, "get_risk_engine", lambda: engine)
    fake_app.trading = trading.TradingService()
    fake_app.risk_engine = engine
    return http


async def _noop(*a, **kw):
    return None


def _store(engine, working_order):
    request = {"epic": "GOLD", "direction": "BUY", "size": 0.5}
    if working_order:
        request.update(type="LIMIT", level=100.0)
    preview = PreviewResult(
        normalized_request=request,
        checks=[RiskCheck(check="size", passed=True, message="ok")],
        all_checks_passed=True,
        account_id="TEST123",
    )
    engine.state.save_preview(preview)
    return preview.preview_id


async def _execute(client, working_order, pid):
    with pytest.raises(ToolError) as exc:
        await client.call_tool(
            TOOLS[working_order][0], {"preview_id": pid, "confirm": True, "timeout_s": 2.0}
        )
    return str(exc.value)


async def _executed(client, working_order, pid):
    """The result of an execute that returns (no tool error)."""
    result = await client.call_tool(
        TOOLS[working_order][0], {"preview_id": pid, "confirm": True, "timeout_s": 2.0}
    )
    return result.data


def _assert_unconfirmed(data, code, reference="o_1"):
    """A result whose confirmation could not be read: TIMEOUT with the SDK's error."""
    if reference is None:
        assert "dealReference" not in data
    else:
        assert data["dealReference"] == reference
    assert data["confirmation"]["status"] == "TIMEOUT"
    assert data["confirmation"]["error"]["code"] == code
    assert "account" in data


def _assert_claimed(engine, pid, reference="o_1"):
    stored = engine.state.load_preview(pid)
    assert stored.executed_at is not None
    assert stored.deal_reference == reference
    assert engine.state.get_order_count(order_day()) == 1


def _json_error(body):
    try:
        jsonlib.loads(body)
    except ValueError as e:
        return str(e)
    raise AssertionError("valid JSON")


async def real_sdk_error(response_or_exc):
    """The exception the SDK's real HTTP client raises for one broker answer (a GET)."""
    from capital_cli.core import config as config_mod

    previous = config_mod._config
    set_config(previous or Config(_env_file=None, **CRED))
    try:
        broker = _Broker()
        broker.routes["GET /x"] = response_or_exc
        with pytest.raises(Exception) as exc:
            await broker.client().get("/x")
    finally:
        config_mod._config = previous
    return exc.value


# --- A1: the complete text of a real 429 --------------------------------------------------


@pytest.mark.parametrize("working_order", [False, True])
async def test_429_on_the_confirmation_poll_returns_the_order_unconfirmed(
    client, fake_app, engine, monkeypatch, working_order
):
    broker = _Broker(**{"GET_/confirms/o_1": _429()})
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, working_order)
    data = await _executed(client, working_order, pid)
    _assert_unconfirmed(data, "RATE_LIMITED")
    assert broker.count(f"POST {TOOLS[working_order][1]}") == 1
    _assert_claimed(engine, pid)


@pytest.mark.parametrize("working_order", [False, True])
async def test_401_on_the_confirmation_poll_returns_the_order_unconfirmed(
    client, fake_app, engine, monkeypatch, working_order
):
    broker = _Broker(**{"GET_/confirms/o_1": httpx.Response(401, json={})})
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, working_order)
    data = await _executed(client, working_order, pid)
    _assert_unconfirmed(data, "AUTH_FAILED")
    assert broker.count(f"POST {TOOLS[working_order][1]}") == 1
    _assert_claimed(engine, pid)


@pytest.mark.parametrize("working_order", [False, True])
async def test_order_post_refused_with_429_says_nothing_was_sent_and_keeps_the_preview(
    client, fake_app, engine, monkeypatch, working_order
):
    broker = _Broker(**{f"POST_{TOOLS[working_order][1]}": _429()})
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, working_order)
    text = await _execute(client, working_order, pid)
    assert text == f"RATE_LIMITED: {LIMITED} {NOT_SENT}"
    assert engine.get_preview(pid).executed_at is None  # reusable
    assert broker.count(f"POST {TOOLS[working_order][1]}") == 1


async def test_429_on_the_pre_send_positions_read_adds_no_sent_sentence(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker()
    broker.routes["GET /positions"] = _429()
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, False)
    text = await _execute(client, False, pid)
    assert text == f"RATE_LIMITED: {LIMITED} {NOT_SENT}"
    assert broker.count("POST /positions") == 0
    assert engine.get_preview(pid).executed_at is None


@pytest.mark.parametrize("working_order", [False, True])
async def test_with_preview_reuse_allow_a_429_on_the_poll_returns_the_order_unconfirmed(
    client, fake_app, monkeypatch, working_order
):
    set_config(
        Config(_env_file=None, **CRED, cap_allow_trading=True, cap_allowed_epics="ALL",
               cap_preview_reuse="allow")
    )
    reset_risk_engine()
    try:
        engine = RiskEngine()
        broker = _Broker(**{"GET_/confirms/o_1": _429()})
        _wire(monkeypatch, fake_app, engine, broker)
        pid = _store(engine, working_order)
        data = await _executed(client, working_order, pid)
        _assert_unconfirmed(data, "RATE_LIMITED")
    finally:
        reset_config()
        reset_risk_engine()


# --- other errors after or around the order POST ----------------------------------------


@pytest.mark.parametrize("working_order", [False, True])
async def test_order_post_timeout_says_the_order_may_have_been_sent(
    client, fake_app, engine, monkeypatch, working_order
):
    broker = _Broker(**{f"POST_{TOOLS[working_order][1]}": httpx.ReadTimeout("timed out")})
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, working_order)
    text = await _execute(client, working_order, pid)
    assert text == f"UPSTREAM_ERROR: Request failed after 1 attempts: timed out. {MAYBE_SENT}"
    assert SDK_SENTENCE not in text
    stored = engine.state.load_preview(pid)
    assert stored.executed_at is not None and stored.deal_reference is None  # claim kept


@pytest.mark.parametrize("working_order", [False, True])
async def test_a_raw_read_error_on_the_order_post_says_may_have_been_sent(
    client, fake_app, engine, monkeypatch, working_order
):
    broker = _Broker(**{f"POST_{TOOLS[working_order][1]}": httpx.ReadError("connection reset")})
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, working_order)
    text = await _execute(client, working_order, pid)
    assert text == (
        f"UPSTREAM_ERROR: Request failed after 1 attempts: connection reset. {MAYBE_SENT}"
    )
    assert SDK_SENTENCE not in text
    assert broker.count(f"POST {TOOLS[working_order][1]}") == 1
    assert engine.state.load_preview(pid).executed_at is not None  # claim kept


@pytest.mark.parametrize("working_order", [False, True])
async def test_a_non_json_200_on_the_order_post_returns_it_without_a_deal_reference(
    client, fake_app, engine, monkeypatch, working_order
):
    broker = _Broker(**{f"POST_{TOOLS[working_order][1]}": httpx.Response(200, text="<html>")})
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, working_order)
    data = await _executed(client, working_order, pid)
    _assert_unconfirmed(data, "UPSTREAM_ERROR", reference=None)
    _assert_claimed(engine, pid, reference=None)


@pytest.mark.parametrize("working_order", [False, True])
async def test_http_500_on_the_order_post_says_may_have_been_sent_once(
    client, fake_app, engine, monkeypatch, working_order
):
    broker = _Broker(
        **{f"POST_{TOOLS[working_order][1]}": httpx.Response(500, json={"errorCode": "error.internal"})}
    )
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, working_order)
    text = await _execute(client, working_order, pid)
    assert text == f"UPSTREAM_ERROR: HTTP 500: error.internal. {MAYBE_SENT}"
    stored = engine.state.load_preview(pid)
    assert stored.executed_at is not None and stored.deal_reference is None  # claim kept


async def test_http_400_on_the_order_post_adds_no_sentence_and_frees_the_preview(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker(
        **{"POST_/positions": httpx.Response(400, json={"errorCode": "error.invalid.size"})}
    )
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, False)
    text = await _execute(client, False, pid)
    assert text == "UPSTREAM_ERROR: HTTP 400: error.invalid.size"
    assert engine.state.load_preview(pid).executed_at is None
    assert engine.state.get_order_count(order_day()) == 0


async def test_a_non_json_confirmation_returns_the_order_unconfirmed(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker(**{"GET_/confirms/o_1": httpx.Response(200, text="<html>")})
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, False)
    data = await _executed(client, False, pid)
    _assert_unconfirmed(data, "INTERNAL_ERROR")
    _assert_claimed(engine, pid)


async def test_the_sdk_sentence_is_the_one_this_server_replaces():
    from capital_cli.core.http_client import _MAY_BE_PROCESSED

    from capital_mcp import server

    assert server._SDK_MAY_BE_PROCESSED == _MAY_BE_PROCESSED == SDK_SENTENCE


async def test_a_raw_error_before_the_claim_is_re_raised_unchanged(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker()
    broker.routes["GET /positions"] = httpx.ReadError("connection reset")
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, False)
    text = await _execute(client, False, pid)
    assert "INTERNAL_ERROR" not in text and "sent" not in text
    assert broker.count("POST /positions") == 0


async def test_cancellation_is_never_swallowed(fake_app, engine, monkeypatch):
    import asyncio

    from capital_mcp.server import _execute_marked

    pid = _store(engine, False)

    async def cancelled():
        raise asyncio.CancelledError

    fake_app.risk_engine = engine
    with pytest.raises(asyncio.CancelledError):
        await _execute_marked(cancelled, pid)


async def test_unreadable_preview_with_a_429_says_nothing_was_sent(client, fake_app):
    # A 4xx certainly did not reach the broker as an order, whatever the store says.
    fake_app.trading.execute_position.side_effect = await real_sdk_error(_429())
    text = await _execute(client, False, "no-such-preview")
    assert text == f"RATE_LIMITED: {LIMITED} {NOT_SENT}"


async def test_unreadable_preview_with_another_error_adds_nothing(client, fake_app):
    from capital_cli.core.errors import PreviewError

    fake_app.trading.execute_position.side_effect = PreviewError(
        "Preview x not found", code="PREVIEW_NOT_FOUND"
    )
    text = await _execute(client, False, "no-such-preview")
    assert text == "PREVIEW_NOT_FOUND: Preview x not found"


async def test_already_used_never_gets_a_sent_sentence_even_when_unreadable(client, fake_app):
    from capital_cli.core.errors import PreviewError

    fake_app.trading.execute_position.side_effect = PreviewError(
        "Preview x was already executed", code=ErrorCode.PREVIEW_ALREADY_USED
    )
    text = await _execute(client, False, "no-such-preview")
    assert text == "PREVIEW_ALREADY_USED: Preview x was already executed"


async def test_already_used_preview_does_not_claim_the_order_was_sent(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker()
    _wire(monkeypatch, fake_app, engine, broker)
    pid = _store(engine, False)
    await client.call_tool(TOOLS[False][0], {"preview_id": pid, "confirm": True})
    text = await _execute(client, False, pid)
    assert text.startswith("PREVIEW_ALREADY_USED:")
    assert "sent before" not in text


# --- B1 / B2: CAP_PREVIEW_REUSE=allow -----------------------------------------------------


@pytest.fixture
def allow_engine():
    set_config(
        Config(_env_file=None, **CRED, cap_allow_trading=True, cap_allowed_epics="ALL",
               cap_preview_reuse="allow")
    )
    reset_risk_engine()
    reset_rate_limiter()
    yield RiskEngine()
    reset_config()
    reset_risk_engine()
    reset_rate_limiter()


async def test_allow_mode_a_state_lock_before_the_post_adds_no_sent_sentence(
    client, fake_app, allow_engine, monkeypatch
):
    from capital_cli.core.errors import CapitalCLIError

    broker = _Broker()
    _wire(monkeypatch, fake_app, allow_engine, broker)
    pid = _store(allow_engine, False)

    def locked(*args, **kwargs):
        raise CapitalCLIError(ErrorCode.INTERNAL_ERROR, "State file is locked: x.lock.")

    # SDK 0.8.2 counts the order right before the POST; a count that fails sends nothing.
    monkeypatch.setattr(allow_engine.state, "increment_order_count", locked)
    text = await _execute(client, False, pid)
    assert text == "INTERNAL_ERROR: State file is locked: x.lock."
    assert broker.count("POST /positions") == 0


async def test_allow_mode_order_post_timeout_says_may_have_been_sent_once(
    client, fake_app, allow_engine, monkeypatch
):
    broker = _Broker(**{"POST_/positions": httpx.ReadTimeout("timed out")})
    _wire(monkeypatch, fake_app, allow_engine, broker)
    pid = _store(allow_engine, False)
    text = await _execute(client, False, pid)
    assert text.endswith(MAYBE_SENT)
    assert SDK_SENTENCE not in text


async def test_allow_mode_a_non_sdk_exception_says_may_have_been_sent(
    client, fake_app, allow_engine
):
    fake_app.risk_engine = allow_engine
    fake_app.trading.execute_position.side_effect = RuntimeError("boom")
    text = await _execute(client, False, _store(allow_engine, False))
    assert text == f"INTERNAL_ERROR: boom. {MAYBE_SENT}"


async def test_allow_mode_a_pre_send_refusal_adds_nothing_confirm(
    client, fake_app, allow_engine, monkeypatch
):
    broker = _Broker()
    _wire(monkeypatch, fake_app, allow_engine, broker)
    pid = _store(allow_engine, False)
    with pytest.raises(ToolError) as exc:
        await client.call_tool(TOOLS[False][0], {"preview_id": pid, "confirm": False})
    assert str(exc.value).startswith("CONFIRM_REQUIRED: ")
    assert "sent" not in str(exc.value)
    assert broker.count("POST /positions") == 0


async def test_allow_mode_a_pre_send_refusal_adds_nothing_preview_not_found(
    client, fake_app, allow_engine, monkeypatch
):
    broker = _Broker()
    _wire(monkeypatch, fake_app, allow_engine, broker)
    text = await _execute(client, False, "no-such-preview")
    assert text.startswith("PREVIEW_NOT_FOUND: ")
    assert "sent" not in text
    assert broker.count("POST /positions") == 0


async def test_allow_mode_after_a_block_mode_claim_returns_the_order_unconfirmed(
    client, fake_app, allow_engine, monkeypatch
):
    """B2: a preview claimed under block (executed_at set), executed after a restart under
    allow: the SDK sends it again; an unreadable confirmation is a TIMEOUT result."""
    broker = _Broker(**{"GET_/confirms/o_1": _429()})
    _wire(monkeypatch, fake_app, allow_engine, broker)
    pid = _store(allow_engine, False)
    stored = allow_engine.state.load_preview(pid)
    claimed = stored.model_copy(update={"executed_at": stored.created_at})
    allow_engine.state.save_preview(claimed)
    allow_engine._preview_cache.clear()
    data = await _executed(client, False, pid)
    assert broker.count("POST /positions") == 1
    _assert_unconfirmed(data, "RATE_LIMITED")


# --- B7: the account rule on a 401 at the order POST ------------------------------------


def _session_manager(monkeypatch, http):
    from capital_cli.core import session as session_mod

    monkeypatch.setattr(session_mod, "get_client", lambda: http)
    sm = session_mod.SessionManager()
    sm.tokens = http.session_tokens
    sm.account_id = "ACC1"
    return sm


def _login(account):
    return httpx.Response(
        200, json={"currentAccountId": account},
        headers={"CST": "cst-2", "X-SECURITY-TOKEN": "xst-2"},
    )  # fmt: skip


def _store_on(engine, account):
    preview = PreviewResult(
        normalized_request={"epic": "GOLD", "direction": "BUY", "size": 0.5},
        checks=[RiskCheck(check="size", passed=True, message="ok")],
        all_checks_passed=True,
        account_id=account,
    )
    engine.state.save_preview(preview)
    return preview.preview_id


async def test_401_on_the_order_post_and_another_account_after_re_login_is_auth_failed(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker(
        **{
            "POST_/positions": httpx.Response(401, json={}),
            "POST_/session": _login("ACC2"),
            "PUT_/session": httpx.Response(400, json={"errorCode": "error.invalid.accountId"}),
        }
    )
    http = broker.client()
    sm = _session_manager(monkeypatch, http)
    _wire(monkeypatch, fake_app, engine, broker, sm=sm, http=http)
    fake_app.session.account_id = "ACC1"
    pid = _store_on(engine, "ACC1")
    text = await _execute(client, False, pid)
    assert text == (
        "AUTH_FAILED: Authentication failed: the session has ended and could not be renewed "
        "on account ACC1 (HTTP 400: error.invalid.accountId). The request was not sent again."
    )
    assert broker.count("POST /positions") == 1
    assert engine.get_preview(pid).executed_at is None  # claim released


async def test_401_on_the_order_post_and_the_same_account_confirmed_sends_it_again(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker(
        **{
            "POST_/positions": [
                httpx.Response(401, json={}),
                httpx.Response(200, json={"dealReference": "o_1"}),
            ],
            "POST_/session": _login("ACC1"),
            "GET_/session": httpx.Response(200, json={"accountId": "ACC1"}),
        }
    )
    http = broker.client()
    sm = _session_manager(monkeypatch, http)
    _wire(monkeypatch, fake_app, engine, broker, sm=sm, http=http)
    fake_app.session.account_id = "ACC1"
    pid = _store_on(engine, "ACC1")
    result = await client.call_tool(
        TOOLS[False][0], {"preview_id": pid, "confirm": True, "timeout_s": 2.0}
    )
    assert result.data["dealReference"] == "o_1"
    assert broker.count("POST /positions") == 2


# --- a redirect on the order POST, and a timeout after a re-login ----------------------


@pytest.mark.parametrize("mode", ["block", "allow"])
@pytest.mark.parametrize("working_order", [False, True])
async def test_a_302_on_the_order_post_is_never_said_to_have_sent_nothing(
    client, fake_app, monkeypatch, request, mode, working_order
):
    """SDK 0.8.2 returns a TIMEOUT result for a 3xx on the order POST; a later SDK may raise
    UPSTREAM_ERROR with its "may have processed" sentence. Either is careful; a text without
    a careful sentence is not."""
    eng = request.getfixturevalue("engine" if mode == "block" else "allow_engine")
    route = TOOLS[working_order][1]
    broker = _Broker(
        **{f"POST_{route}": httpx.Response(302, headers={"Location": "https://x.test/"})}
    )
    _wire(monkeypatch, fake_app, eng, broker)
    pid = _store(eng, working_order)
    try:
        data = await _executed(client, working_order, pid)
    except ToolError as exc:
        text = str(exc)
        assert text.endswith(MAYBE_SENT) and text.count(MAYBE_SENT) == 1
        assert SDK_SENTENCE not in text
    else:
        assert data["confirmation"]["status"] == "TIMEOUT"
    assert broker.count(f"POST {route}") == 1
    assert eng.state.get_order_count(order_day()) == 1  # counted, not undone
    if mode == "block":
        assert eng.state.load_preview(pid).executed_at is not None  # claim kept


async def test_401_on_the_order_post_then_a_timeout_after_re_login_says_may_have_been_sent(
    client, fake_app, engine, monkeypatch
):
    broker = _Broker(
        **{
            "POST_/positions": [httpx.Response(401, json={}), httpx.ReadTimeout("timed out")],
            "POST_/session": _login("ACC1"),
            "GET_/session": httpx.Response(200, json={"accountId": "ACC1"}),
        }
    )
    http = broker.client()
    sm = _session_manager(monkeypatch, http)
    _wire(monkeypatch, fake_app, engine, broker, sm=sm, http=http)
    fake_app.session.account_id = "ACC1"
    pid = _store_on(engine, "ACC1")
    text = await _execute(client, False, pid)
    assert text.endswith(MAYBE_SENT) and text.count(MAYBE_SENT) == 1
    assert SDK_SENTENCE not in text
    assert broker.count("POST /positions") == 2
    assert engine.state.load_preview(pid).executed_at is not None  # claim kept


# --- allow mode: a count that rose is evidence the order may have been sent ---------------


@pytest.mark.parametrize(
    "answer, code",
    [
        (httpx.ConnectError("refused"), "UPSTREAM_ERROR"),
        (httpx.Response(500, json={"errorCode": "error.too-many.requests"}), "RATE_LIMITED"),
    ],
    ids=["connect_error", "500_too_many_requests"],
)
async def test_allow_mode_an_sdk_error_after_the_count_says_may_have_been_sent(
    client, fake_app, allow_engine, monkeypatch, answer, code
):
    broker = _Broker(**{"POST_/positions": answer})
    _wire(monkeypatch, fake_app, allow_engine, broker)
    pid = _store(allow_engine, False)
    text = await _execute(client, False, pid)
    assert text.startswith(f"{code}: ")
    assert SDK_SENTENCE not in text  # the SDK did not add its sentence to this one
    assert text.endswith(MAYBE_SENT) and text.count(MAYBE_SENT) == 1
    assert NOT_SENT not in text
    assert allow_engine.state.get_order_count(order_day()) == 1  # counted, not undone
    assert broker.count("POST /positions") == 1


@pytest.mark.parametrize("readable", [True, False])
async def test_allow_mode_only_a_readable_count_that_rose_is_evidence(
    fake_app, allow_engine, monkeypatch, readable
):
    from capital_cli.core.errors import UpstreamError

    from capital_mcp.server import _SENT_MARK, _execute_marked

    fake_app.risk_engine = allow_engine
    pid = _store(allow_engine, False)
    if not readable:

        def unreadable(day):
            raise OSError("state file unreadable")

        monkeypatch.setattr(allow_engine.state, "get_order_count", unreadable)

    async def counted_then_failed():
        allow_engine.state.increment_order_count(order_day())
        raise UpstreamError("HTTP 503: x", status_code=503)

    with pytest.raises(UpstreamError) as exc:
        await _execute_marked(counted_then_failed, pid)
    assert getattr(exc.value, _SENT_MARK, False) == ("maybe" if readable else False)


# --- allow mode across 00:00 UTC: the count of another day is no evidence ----------------


class _Clock:
    """The SDK's order day, moved to the next day by the fake broker mid-execute."""

    def __init__(self, monkeypatch):
        from capital_cli.core import risk

        self.day = "2026-12-19"
        monkeypatch.setattr(risk, "order_day", lambda: self.day)
        monkeypatch.setattr(trading, "order_day", lambda: self.day)

    def next_day_then(self, answer):
        """A route answer that moves the day to the next one, then gives `answer`."""

        def route(request):
            self.day = "2026-12-20"
            if isinstance(answer, BaseException):
                raise answer
            return answer

        return route


class _CallableBroker(_Broker):
    def handler(self, request):
        answer = self.routes[f"{request.method} {request.url.path}"]
        if callable(answer) and not isinstance(answer, httpx.Response):
            self.calls.append(f"{request.method} {request.url.path}")
            return answer(request)
        return super().handler(request)


@pytest.mark.parametrize("counted_on", ["old_day", "new_day"])
async def test_allow_mode_an_error_across_midnight_says_may_have_been_sent(
    client, fake_app, allow_engine, monkeypatch, counted_on
):
    clock = _Clock(monkeypatch)
    allow_engine.state.increment_order_count(clock.day, by=3)  # earlier orders that day
    broker = _CallableBroker()
    refused = httpx.ConnectError("refused")
    if counted_on == "old_day":  # counted before 00:00, the POST fails after it
        broker.routes["POST /positions"] = clock.next_day_then(refused)
    else:  # 00:00 passes before the SDK counts: it counts on the new day
        broker.routes["GET /positions"] = clock.next_day_then(
            httpx.Response(200, json={"positions": []})
        )
        broker.routes["POST /positions"] = refused
    _wire(monkeypatch, fake_app, allow_engine, broker)
    pid = _store(allow_engine, False)
    text = await _execute(client, False, pid)
    assert text.startswith("UPSTREAM_ERROR: ")
    assert text.endswith(MAYBE_SENT) and text.count(MAYBE_SENT) == 1
    assert broker.count("POST /positions") == 1


@pytest.mark.parametrize(
    "answer",
    [_429(), httpx.Response(400, json={"errorCode": "error.invalid.size"})],
    ids=["429", "400"],
)
async def test_allow_mode_a_certain_refusal_across_midnight_gets_no_sentence(
    client, fake_app, allow_engine, monkeypatch, answer
):
    clock = _Clock(monkeypatch)
    broker = _CallableBroker()
    broker.routes["POST /positions"] = clock.next_day_then(answer)
    _wire(monkeypatch, fake_app, allow_engine, broker)
    pid = _store(allow_engine, False)
    text = await _execute(client, False, pid)
    assert MAYBE_SENT not in text and SENT not in text
    assert broker.count("POST /positions") == 1
