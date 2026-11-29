"""Shared fixtures: a fake CapitalComApp and an in-memory FastMCP client.

Tools are exercised through FastMCP's in-memory transport with
capital_mcp.context.get_app monkeypatched to a fake whose services are
AsyncMocks — no network, no credentials.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import capital_mcp.context as ctx


@pytest.fixture(autouse=True)
def _isolated_sdk_state(request, tmp_path_factory):
    """No offline test may touch the user's real SDK state file.

    Points ``CAPCTL_STATE_FILE`` at a temp file and rebuilds the SDK's global
    state store around each test. The e2e suite manages its own session-wide
    file (tests/e2e/conftest.py), so it is left alone here.
    """
    if "e2e" in request.node.path.parts:
        yield
        return
    from capital_cli.core.state import reset_state_store

    state = tmp_path_factory.mktemp("sdk-state") / "state.json"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CAPCTL_STATE_FILE", str(state))
        # The bundle entry script sets this marker; record it so it is undone after the test.
        for name in ("CAPITALCOM_MCP_BUNDLE", "CAPITALCOM_MCP_BUNDLE_ERROR"):
            mp.setenv(name, "")
            mp.delenv(name)
        reset_state_store()
        yield
    reset_state_store()


@pytest.fixture
def fake_app():
    """A fake CapitalComApp with AsyncMock services and a sync session.get_status()."""
    session = MagicMock()
    session.ensure_logged_in = AsyncMock(return_value=None)
    session.login = AsyncMock(return_value={"accountId": "TEST123"})
    session.ping = AsyncMock(return_value={"status": "OK"})
    session.logout = AsyncMock(return_value=None)
    session.switch_account = AsyncMock(return_value={})
    session.get_status = MagicMock(
        return_value=SimpleNamespace(
            model_dump=lambda: {"logged_in": True, "account_id": "TEST123"},
            account_id="TEST123",
        )
    )

    session.config = SimpleNamespace(cap_default_account_id=None)
    session.account_id = "TEST123"

    app = SimpleNamespace(
        session=session,
        markets=AsyncMock(),
        accounts=AsyncMock(),
        watchlists=AsyncMock(),
        trading=AsyncMock(),
        stream=MagicMock(),  # iterators set per-test
        config=SimpleNamespace(cap_env=SimpleNamespace(value="demo"), cap_ws_enabled=False, cap_preview_cache_ttl_s=120,
                               cap_default_account_id=None),
        risk_policy=SimpleNamespace(
            allow_trading=False,
            allowed_epics=["GOLD", "SILVER"],
            max_position_size=1.0,
            max_working_order_size=1.0,
            max_open_positions=3,
            max_orders_per_day=20,
            require_explicit_confirm=True,
            dry_run=False,
            preview_reuse="block",
            limit_sources={
                "max_orders_per_day": "default",
                "max_open_positions": "default",
                "max_position_size": "default",
                "max_working_order_size": "default",
            },
        ),
    )
    return app


@pytest.fixture
def patch_app(monkeypatch, fake_app):
    """Patch context.get_app (and the server's imported reference) to the fake."""
    # Clear any process-global app left behind by other tests so the lifespan's
    # shutdown does not try to __aexit__ a stale (non-async-context) instance.
    ctx.reset_app()
    monkeypatch.setattr(ctx, "get_app", lambda: fake_app)
    import capital_mcp.server as server
    monkeypatch.setattr(server, "get_app", lambda: fake_app)
    # The SDK risk engine the server's execute / amend re-checks read. By default trading is
    # off there, so those re-checks leave every call to the (mocked) SDK service. A test sets
    # fake_app.risk_engine to exercise them.
    default = SimpleNamespace(
        config=SimpleNamespace(
            cap_allow_trading=False, cap_dry_run=False, cap_require_explicit_confirm=True
        )
    )
    monkeypatch.setattr(
        server, "_risk_engine", lambda: getattr(fake_app, "risk_engine", default), raising=False
    )
    return fake_app


@pytest.fixture
async def client(patch_app):
    """An in-memory FastMCP client bound to the server, with get_app patched."""
    from fastmcp import Client

    from capital_mcp.server import mcp

    async with Client(mcp) as c:
        yield c
