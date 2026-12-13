"""An error after the order was sent must say so; one before it must not.

The real SDK TradingService and risk engine run against a fake HTTP layer, so the preview
state is the SDK's own. Only the broker (HTTP) is faked.
"""

from types import SimpleNamespace

import pytest
from capital_cli.core.config import Config, reset_config, set_config
from capital_cli.core.errors import ErrorCode, RateLimitedError, SessionError
from capital_cli.core.models import PreviewResult, RiskCheck
from capital_cli.core.risk import RiskEngine, reset_risk_engine
from capital_cli.services import confirmations, trading
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio

NOT_SENT = "The broker's rate limit was reached. Nothing was sent again; wait before trying again."
SENT = (
    "The order was sent before this error. Check cap_trade_positions_list and "
    "cap_trade_orders_list before trying again."
)
SENT_MAYBE = (
    "The order may have been sent before this error. Check cap_trade_positions_list and "
    "cap_trade_orders_list before trying again."
)
MAYBE = (
    "The broker's rate limit was reached. The request may already have been processed; check "
    "cap_trade_positions_list and cap_trade_orders_list before repeating it."
)
MAYBE_SENT = (
    "The order may have been sent before this error. Check cap_trade_positions_list and "
    "cap_trade_orders_list before trying again."
)
CRED = {"cap_api_key": "key-secret-1", "cap_identifier": "id-secret-2", "cap_api_password": "pw-secret-3"}

TOOLS = {
    False: ("cap_trade_execute_position", "/positions"),
    True: ("cap_trade_execute_working_order", "/workingorders"),
}


class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class _Http:
    """Fake broker: the order POST and the confirms GET can each be made to fail."""

    def __init__(self, post_error=None, confirm_error=None):
        self.post_error, self.confirm_error, self.posts = post_error, confirm_error, 0

    async def get(self, path, **kw):
        if path.startswith("/confirms/"):
            if self.confirm_error:
                raise self.confirm_error
            return _Resp({"dealStatus": "ACCEPTED", "dealId": "d1"})
        return _Resp({"positions": []})

    async def post(self, path, json=None, **kw):
        self.posts += 1
        if self.post_error:
            raise self.post_error
        return _Resp({"dealReference": "o_1"})


@pytest.fixture
def engine():
    set_config(
        Config(_env_file=None, **CRED, cap_allow_trading=True, cap_allowed_epics="ALL")
    )
    reset_risk_engine()
    yield RiskEngine()
    reset_config()
    reset_risk_engine()


def _wire(monkeypatch, fake_app, engine, http):
    sm = SimpleNamespace(account_id="TEST123", ensure_logged_in=_noop)
    monkeypatch.setattr(trading, "get_client", lambda: http)
    monkeypatch.setattr(confirmations, "get_client", lambda: http)
    monkeypatch.setattr(trading, "get_session_manager", lambda: sm)
    monkeypatch.setattr(trading, "get_risk_engine", lambda: engine)
    fake_app.trading = trading.TradingService()
    fake_app.risk_engine = engine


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


def _limited():
    return RateLimitedError("Too many requests: 429", status_code=429)


def _auth():
    return SessionError("Authentication failed: 401", code=ErrorCode.AUTH_FAILED)


@pytest.mark.parametrize("working_order", [False, True])
@pytest.mark.parametrize(
    ("make", "code"), [(_limited, "RATE_LIMITED"), (_auth, "AUTH_FAILED")], ids=["429", "401"]
)
async def test_error_on_the_confirmation_poll_says_the_order_was_sent(
    client, fake_app, engine, monkeypatch, working_order, make, code
):
    http = _Http(confirm_error=make())
    _wire(monkeypatch, fake_app, engine, http)
    pid = _store(engine, working_order)
    text = await _execute(client, working_order, pid)
    assert text.startswith(f"{code}: ")
    assert text.endswith(SENT) and text.count(SENT) == 1
    if code == "RATE_LIMITED":
        assert NOT_SENT in text  # the Task 1 sentence stays, the new one follows it
    assert http.posts == 1
    assert engine.get_preview(pid).executed_at is not None  # consumed


@pytest.mark.parametrize("working_order", [False, True])
async def test_order_post_refused_with_429_says_nothing_was_sent_and_keeps_the_preview(
    client, fake_app, engine, monkeypatch, working_order
):
    http = _Http(post_error=_limited())
    _wire(monkeypatch, fake_app, engine, http)
    pid = _store(engine, working_order)
    text = await _execute(client, working_order, pid)
    assert text == f"RATE_LIMITED: Too many requests: 429 {NOT_SENT}"
    assert engine.get_preview(pid).executed_at is None  # reusable
    assert http.posts == 1


@pytest.mark.parametrize("working_order", [False, True])
async def test_order_post_timeout_says_the_order_may_have_been_sent(
    client, fake_app, engine, monkeypatch, working_order
):
    from capital_cli.core.errors import UpstreamError

    http = _Http(post_error=UpstreamError("Request timed out"))
    _wire(monkeypatch, fake_app, engine, http)
    pid = _store(engine, working_order)
    text = await _execute(client, working_order, pid)
    assert text.endswith(MAYBE_SENT) and SENT not in text
    stored = engine.state.load_preview(pid)
    assert stored.executed_at is not None and stored.deal_reference is None  # claim kept


async def test_unreadable_preview_with_an_upstream_error_says_may_have_been_sent(
    client, fake_app
):
    fake_app.trading.execute_position.side_effect = RateLimitedError("Too many requests: 429")
    text = await _execute(client, False, "no-such-preview")
    assert text.endswith(MAYBE_SENT)


async def test_unreadable_preview_with_another_error_adds_nothing(client, fake_app):
    from capital_cli.core.errors import PreviewError

    fake_app.trading.execute_position.side_effect = PreviewError(
        "Preview x not found", code="PREVIEW_NOT_FOUND"
    )
    text = await _execute(client, False, "no-such-preview")
    assert "sent" not in text


async def test_already_used_never_gets_a_sent_sentence_even_when_unreadable(client, fake_app):
    from capital_cli.core.errors import PreviewError

    fake_app.trading.execute_position.side_effect = PreviewError(
        "Preview x was already executed", code=ErrorCode.PREVIEW_ALREADY_USED
    )
    text = await _execute(client, False, "no-such-preview")
    assert "sent before" not in text


async def test_already_used_preview_does_not_claim_the_order_was_sent(
    client, fake_app, engine, monkeypatch
):
    http = _Http()
    _wire(monkeypatch, fake_app, engine, http)
    pid = _store(engine, False)
    await client.call_tool(TOOLS[False][0], {"preview_id": pid, "confirm": True})
    text = await _execute(client, False, pid)
    assert text.startswith("PREVIEW_ALREADY_USED:")
    assert "sent before" not in text


_AMBIGUOUS = [
    ("cap_trade_positions_close", {"deal_id": "d1", "confirm": True}, "close_position"),
    ("cap_trade_orders_cancel", {"deal_id": "o1", "confirm": True}, "cancel_order"),
    ("cap_trade_positions_amend", {"deal_id": "d1", "stop_level": 1.0, "confirm": True}, "amend_position"),
    ("cap_trade_orders_amend", {"deal_id": "o1", "level": 2.0, "confirm": True}, "amend_order"),
]


@pytest.mark.parametrize(("tool", "args", "method"), _AMBIGUOUS)
async def test_rate_limit_on_a_mutation_says_it_may_have_been_processed(
    client, fake_app, tool, args, method
):
    getattr(fake_app.trading, method).side_effect = _limited()
    with pytest.raises(ToolError) as exc:
        await client.call_tool(tool, args)
    assert str(exc.value) == f"RATE_LIMITED: Too many requests: 429 {MAYBE}"
    assert NOT_SENT not in str(exc.value)


@pytest.mark.parametrize("working_order", [False, True])
async def test_with_preview_reuse_allow_the_sentence_says_may_have_been_sent(
    client, fake_app, monkeypatch, working_order
):
    set_config(
        Config(_env_file=None, **CRED, cap_allow_trading=True, cap_allowed_epics="ALL",
               cap_preview_reuse="allow")
    )
    reset_risk_engine()
    try:
        engine = RiskEngine()
        http = _Http(confirm_error=_limited())
        _wire(monkeypatch, fake_app, engine, http)
        pid = _store(engine, working_order)
        text = await _execute(client, working_order, pid)
        assert text.endswith(SENT_MAYBE) and text.count(SENT_MAYBE) == 1
        assert SENT not in text
    finally:
        reset_config()
        reset_risk_engine()
