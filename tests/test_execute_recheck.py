"""Execute re-checks the allowlist, daily limit and size limit against the CURRENT settings.

A real SDK RiskEngine and StateStore (a temp state file) hold the previews; the SDK's execute
service stays the fake's AsyncMock, so "nothing sent" means that mock was never awaited.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from capital_cli.core.config import Config, reset_config, set_config
from capital_cli.core.errors import ErrorCode, PreviewError
from capital_cli.core.models import PreviewResult, RiskCheck
from capital_cli.core.risk import RiskEngine, reset_risk_engine
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio

TOOLS = {
    False: ("cap_trade_execute_position", "execute_position"),
    True: ("cap_trade_execute_working_order", "execute_working_order"),
}


def _engine(**settings) -> RiskEngine:
    base = {
        "cap_api_key": "k", "cap_identifier": "i", "cap_api_password": "p",
        "cap_allow_trading": True, "cap_allowed_epics": "ALL",
    }  # fmt: skip
    set_config(Config(_env_file=None, **{**base, **settings}))
    reset_risk_engine()
    return RiskEngine()


@pytest.fixture(autouse=True)
def _reset_sdk_globals():
    yield
    reset_config()
    reset_risk_engine()


def _store(engine, *, epic="BTCUSD", size=0.5, working_order=False, **fields) -> str:
    request = {"epic": epic, "direction": "BUY", "size": size}
    if working_order:
        request.update(type="LIMIT", level=100.0)
    preview = PreviewResult(
        normalized_request=fields.pop("normalized_request", request),
        checks=[RiskCheck(check="size", passed=True, message="ok")],
        all_checks_passed=fields.pop("all_checks_passed", True),
        account_id=fields.pop("account_id", "TEST123"),
        **fields,
    )
    engine.state.save_preview(preview)
    return preview.preview_id


async def _call(client, working_order, preview_id, confirm=True):
    tool, _ = TOOLS[working_order]
    return await client.call_tool(tool, {"preview_id": preview_id, "confirm": confirm})


def _sdk(fake_app, working_order):
    return getattr(fake_app.trading, TOOLS[working_order][1])


@pytest.mark.parametrize("working_order", [False, True])
async def test_epic_no_longer_allowed_is_refused(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="ETHUSD")
    pid = _store(engine, working_order=working_order)
    with pytest.raises(ToolError) as exc:
        await _call(client, working_order, pid)
    assert str(exc.value) == (
        "EPIC_NOT_ALLOWED: BTCUSD is not in the allowed markets (CAP_ALLOWED_EPICS). "
        "Create a new preview after changing the setting."
    )
    _sdk(fake_app, working_order).assert_not_awaited()


@pytest.mark.parametrize("working_order", [False, True])
async def test_size_over_the_current_limit_is_refused(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(
        cap_max_position_size=0.1, cap_max_working_order_size=0.2
    )
    pid = _store(engine, working_order=working_order)
    with pytest.raises(ToolError) as exc:
        await _call(client, working_order, pid)
    limit, setting = (0.2, "CAP_MAX_WORKING_ORDER_SIZE") if working_order else (0.1, "CAP_MAX_POSITION_SIZE")
    assert str(exc.value) == f"RISK_LIMIT: Size 0.5 exceeds the limit of {limit} set by {setting}."
    _sdk(fake_app, working_order).assert_not_awaited()


@pytest.mark.parametrize("working_order", [False, True])
async def test_daily_limit_reached_is_refused(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_max_orders_per_day=2)
    pid = _store(engine, working_order=working_order)
    today = datetime.now(UTC).date().isoformat()
    engine.state.increment_order_count(today)
    engine.state.increment_order_count(today)
    with pytest.raises(ToolError) as exc:
        await _call(client, working_order, pid)
    assert str(exc.value) == (
        "RISK_LIMIT: Daily order limit reached (2/2 today, resets at 00:00 UTC). "
        "The limit is set by CAP_MAX_ORDERS_PER_DAY."
    )
    _sdk(fake_app, working_order).assert_not_awaited()


@pytest.mark.parametrize("working_order", [False, True])
@pytest.mark.parametrize("count", ['"3"', "null", "[3]"])
async def test_an_order_count_that_cannot_be_read_sends_nothing(
    client, fake_app, working_order, count
):
    """SDK 0.8.3 refuses to count from zero: the error names the state file."""
    fake_app.risk_engine = engine = _engine(cap_max_orders_per_day=2)
    pid = _store(engine, working_order=working_order)
    today = datetime.now(UTC).date().isoformat()
    path = Path(engine.state.path)
    text = path.read_text()
    assert text.endswith("}")
    path.write_text(f'{text[:-1]}, "order_counter": {{"date": "{today}", "count": {count}}}}}')
    with pytest.raises(ToolError) as exc:
        await _call(client, working_order, pid)
    message = str(exc.value)
    assert message.startswith("INTERNAL_ERROR: The order count in the state file cannot be read")
    assert str(path) in message
    assert "may have been sent" not in message
    _sdk(fake_app, working_order).assert_not_awaited()
    assert engine.state.load_preview(pid).executed_at is None  # not claimed


async def test_three_advance_previews_cannot_pass_a_daily_limit_of_two(client, fake_app):
    """Re-test N1: previews made in advance used to all execute."""
    fake_app.risk_engine = engine = _engine(cap_max_orders_per_day=2)
    ids = [_store(engine) for _ in range(3)]
    today = datetime.now(UTC).date().isoformat()

    async def placed(*_args, **_kwargs):
        engine.state.increment_order_count(today)  # what the SDK does after a POST
        return {"dealReference": "o_1"}

    fake_app.trading.execute_position.side_effect = placed
    await _call(client, False, ids[0])
    await _call(client, False, ids[1])
    with pytest.raises(ToolError, match="RISK_LIMIT: Daily order limit reached \\(2/2"):
        await _call(client, False, ids[2])
    assert fake_app.trading.execute_position.await_count == 2


@pytest.mark.parametrize("working_order", [False, True])
async def test_a_preview_within_the_current_limits_executes(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="btcusd", cap_max_orders_per_day=2)
    pid = _store(engine, working_order=working_order)
    engine.state.increment_order_count(datetime.now(UTC).date().isoformat())
    _sdk(fake_app, working_order).return_value = {"dealReference": "o_1"}
    result = await _call(client, working_order, pid)
    assert result.data["dealReference"] == "o_1"
    _sdk(fake_app, working_order).assert_awaited_once()


def _state_bytes(engine) -> bytes:
    return Path(engine.state.path).read_bytes()


@pytest.mark.parametrize("working_order", [False, True])
async def test_the_recheck_never_writes_or_claims(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_max_position_size=0.1, cap_max_working_order_size=0.1)
    pid = _store(engine, working_order=working_order)
    before = _state_bytes(engine)
    with pytest.raises(ToolError, match="RISK_LIMIT"):
        await _call(client, working_order, pid)
    assert _state_bytes(engine) == before
    assert engine.state.load_preview(pid).executed_at is None


@pytest.mark.parametrize("working_order", [False, True])
async def test_confirm_false_is_left_to_the_sdk(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="ETHUSD")  # would be refused
    pid = _store(engine, working_order=working_order)
    from capital_cli.core.errors import ConfirmRequiredError

    _sdk(fake_app, working_order).side_effect = ConfirmRequiredError()
    with pytest.raises(ToolError) as exc:
        await _call(client, working_order, pid, confirm=False)
    assert str(exc.value).startswith("CONFIRM_REQUIRED:")
    _sdk(fake_app, working_order).assert_awaited_once()


@pytest.mark.parametrize(
    "settings,code",
    [({"cap_allow_trading": False, "cap_allowed_epics": ""}, "TRADING_DISABLED"),
     ({"cap_dry_run": True, "cap_allowed_epics": "ETHUSD"}, "DRY_RUN_ENABLED")],
)  # fmt: skip
async def test_trading_off_and_dry_run_are_left_to_the_sdk(client, fake_app, settings, code):
    fake_app.risk_engine = engine = _engine(cap_max_position_size=0.1, **settings)
    pid = _store(engine)
    from capital_cli.core.errors import CapitalCLIError

    fake_app.trading.execute_position.side_effect = CapitalCLIError(code, "sdk says no")
    with pytest.raises(ToolError, match=f"^{code}:"):
        await _call(client, False, pid)
    fake_app.trading.execute_position.assert_awaited_once()


def _sdk_error(code):
    return PreviewError("sdk says no", code=code)


@pytest.mark.parametrize("working_order", [False, True])
async def test_expired_preview_surfaces_the_sdk_error_and_is_not_touched(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="ETHUSD", cap_preview_cache_ttl_s=60)
    pid = _store(
        engine, working_order=working_order, created_at=datetime.now(UTC) - timedelta(seconds=120)
    )
    before = _state_bytes(engine)
    _sdk(fake_app, working_order).side_effect = _sdk_error(ErrorCode.PREVIEW_EXPIRED)
    with pytest.raises(ToolError, match="^PREVIEW_EXPIRED:"):
        await _call(client, working_order, pid)
    _sdk(fake_app, working_order).assert_awaited_once()
    assert _state_bytes(engine) == before  # the SDK removes it, not the re-check


@pytest.mark.parametrize("working_order", [False, True])
async def test_already_used_preview_surfaces_the_sdk_error(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="ETHUSD")
    pid = _store(engine, working_order=working_order, executed_at=datetime.now(UTC))
    _sdk(fake_app, working_order).side_effect = _sdk_error(ErrorCode.PREVIEW_ALREADY_USED)
    with pytest.raises(ToolError, match="^PREVIEW_ALREADY_USED:"):
        await _call(client, working_order, pid)
    _sdk(fake_app, working_order).assert_awaited_once()


@pytest.mark.parametrize("working_order", [False, True])
async def test_other_account_and_failed_checks_surface_the_sdk_error(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="ETHUSD")
    other = _store(engine, working_order=working_order, account_id="OTHER")
    failed = _store(engine, working_order=working_order, all_checks_passed=False)
    for pid, code in ((other, ErrorCode.PREVIEW_ACCOUNT_MISMATCH), (failed, ErrorCode.PREVIEW_CHECKS_FAILED)):
        _sdk(fake_app, working_order).side_effect = _sdk_error(code)
        with pytest.raises(ToolError, match=f"^{code}:"):
            await _call(client, working_order, pid)
    assert _sdk(fake_app, working_order).await_count == 2


@pytest.mark.parametrize("working_order", [False, True])
async def test_wrong_kind_surfaces_the_sdk_error(client, fake_app, working_order):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="ETHUSD")
    pid = _store(engine, working_order=not working_order)
    _sdk(fake_app, working_order).side_effect = _sdk_error(ErrorCode.INVALID_REQUEST)
    with pytest.raises(ToolError, match="^INVALID_REQUEST:"):
        await _call(client, working_order, pid)
    _sdk(fake_app, working_order).assert_awaited_once()


async def test_unknown_preview_gives_the_sdk_not_found(client, fake_app):
    fake_app.risk_engine = _engine()
    with pytest.raises(ToolError, match="^PREVIEW_NOT_FOUND: Preview nope not found"):
        await _call(client, False, "nope")
    fake_app.trading.execute_position.assert_not_awaited()


@pytest.mark.parametrize(
    "request_",
    [{"direction": "BUY", "size": 0.5}, {"epic": "BTCUSD", "direction": "BUY"},
     {"epic": "BTCUSD", "size": "0.5"}, {"epic": "", "size": 0.5}, {"epic": "BTCUSD", "size": True},
     {"epic": "BTCUSD", "size": float("nan")}],
)  # fmt: skip
async def test_unreadable_preview_fails_closed(client, fake_app, request_):
    fake_app.risk_engine = engine = _engine()
    pid = _store(engine, normalized_request=request_)
    with pytest.raises(ToolError) as exc:
        await _call(client, False, pid)
    assert str(exc.value) == (
        "RISK_LIMIT: This preview cannot be re-checked against the current limits. "
        "Create a new preview."
    )
    fake_app.trading.execute_position.assert_not_awaited()


async def test_preview_only_in_this_process_cache_is_rechecked(client, fake_app):
    fake_app.risk_engine = engine = _engine(cap_allowed_epics="ETHUSD")
    preview = PreviewResult(
        normalized_request={"epic": "BTCUSD", "direction": "BUY", "size": 0.5},
        checks=[], all_checks_passed=True, account_id="TEST123",
    )  # fmt: skip
    engine._preview_cache[preview.preview_id] = preview  # the state file has no record
    with pytest.raises(ToolError, match="^EPIC_NOT_ALLOWED:"):
        await _call(client, False, preview.preview_id)
    fake_app.trading.execute_position.assert_not_awaited()


async def test_refusals_carry_the_bundle_hint_and_live_warning(client, fake_app, monkeypatch):
    monkeypatch.setenv("CAPITALCOM_MCP_BUNDLE", "1")
    fake_app.config.cap_env.value = "live"
    fake_app.risk_engine = engine = _engine(cap_max_position_size=0.1, cap_allowed_epics="ETHUSD")
    pid = _store(engine, epic="ETHUSD")
    with pytest.raises(ToolError) as exc:
        await _call(client, False, pid)
    assert str(exc.value).endswith(
        'In the Claude Desktop extension, change "Max order size" in the extension\'s settings. '
        "This is a real-money account."
    )
    pid = _store(engine, epic="BTCUSD")
    with pytest.raises(ToolError) as exc:
        await _call(client, False, pid)
    assert str(exc.value).endswith(
        'In the Claude Desktop extension, change "Allowed EPICs" in the extension\'s settings. '
        "This is a real-money account."
    )


def _slow_placer(engine, *, fail_first=False):
    """A fake SDK execute that awaits the network before counting the order, as the SDK does."""
    today = datetime.now(UTC).date().isoformat()
    calls = {"n": 0}

    async def placed(*_args, **_kwargs):
        calls["n"] += 1
        await asyncio.sleep(0.01)
        if fail_first and calls["n"] == 1:
            raise RuntimeError("network down")
        engine.state.increment_order_count(today)
        return {"dealReference": f"o_{calls['n']}"}

    return placed


@pytest.mark.parametrize("kinds", [(False, False, False), (True, True, True), (False, True, False)])
async def test_parallel_executes_cannot_pass_the_daily_limit(client, fake_app, kinds):
    """Re-test: three parallel executes against a daily limit of 2 all got through."""
    fake_app.risk_engine = engine = _engine(cap_max_orders_per_day=2)
    ids = [_store(engine, working_order=kind) for kind in kinds]
    placer = _slow_placer(engine)
    fake_app.trading.execute_position.side_effect = placer
    fake_app.trading.execute_working_order.side_effect = placer
    results = await asyncio.gather(
        *(_call(client, kind, pid) for kind, pid in zip(kinds, ids, strict=True)),
        return_exceptions=True,
    )
    refused = [r for r in results if isinstance(r, Exception)]
    assert len(refused) == 1
    assert isinstance(refused[0], ToolError)
    assert str(refused[0]).startswith(
        "RISK_LIMIT: Daily order limit reached (2/2 today, resets at 00:00 UTC)."
    )
    trading = fake_app.trading
    assert trading.execute_position.await_count + trading.execute_working_order.await_count == 2


async def test_a_failing_execute_releases_the_lock(client, fake_app):
    fake_app.risk_engine = engine = _engine(cap_max_orders_per_day=2)
    ids = [_store(engine) for _ in range(2)]
    fake_app.trading.execute_position.side_effect = _slow_placer(engine, fail_first=True)
    with pytest.raises(ToolError):
        await _call(client, False, ids[0])
    result = await asyncio.wait_for(_call(client, False, ids[1]), timeout=2)
    assert result.data["dealReference"] == "o_2"
