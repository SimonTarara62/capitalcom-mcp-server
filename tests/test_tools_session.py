import pytest

pytestmark = pytest.mark.asyncio


async def test_session_status(client, fake_app):
    result = await client.call_tool("cap_session_status", {})
    assert result.data == {"logged_in": True, "account_id": "TEST123"}


async def test_session_login_adds_active_account(client, fake_app):
    result = await client.call_tool("cap_session_login", {"force": True})
    fake_app.session.login.assert_awaited_once_with(force=True, account_id=None)
    assert result.data["active_account_id"] == "TEST123"


async def test_session_logout(client, fake_app):
    result = await client.call_tool("cap_session_logout", {})
    fake_app.session.logout.assert_awaited_once()
    assert result.data == {"message": "Logged out successfully"}


async def test_session_switch_account(client, fake_app):
    fake_app.session.switch_account = __import__("unittest").mock.AsyncMock(
        return_value={"trailingStopsEnabled": False}
    )
    result = await client.call_tool("cap_session_switch_account", {"account_id": "ACC2"})
    fake_app.session.switch_account.assert_awaited_once_with("ACC2")
    assert result.data["active_account_id"] == "TEST123"


def _status(account):
    from types import SimpleNamespace

    return SimpleNamespace(model_dump=lambda: {}, account_id=account)


async def test_login_switches_to_requested_account_on_reused_session(client, fake_app):
    fake_app.session.get_status.side_effect = [_status("A"), _status("B")]
    result = await client.call_tool("cap_session_login", {"account_id": "B"})
    fake_app.session.switch_account.assert_awaited_once_with("B")
    assert result.data["active_account_id"] == "B"


async def test_login_does_not_switch_when_already_on_account(client, fake_app):
    fake_app.session.get_status.return_value = _status("B")
    result = await client.call_tool("cap_session_login", {"account_id": "B"})
    fake_app.session.switch_account.assert_not_awaited()
    assert result.data["active_account_id"] == "B"


async def test_login_does_not_switch_without_account_id(client, fake_app):
    await client.call_tool("cap_session_login", {})
    fake_app.session.switch_account.assert_not_awaited()


async def test_login_switch_failure_propagates(client, fake_app):
    from fastmcp.exceptions import ToolError

    fake_app.session.get_status.return_value = _status("A")
    fake_app.session.switch_account.side_effect = RuntimeError("boom")
    with pytest.raises(ToolError):
        await client.call_tool("cap_session_login", {"account_id": "B"})


_PIN_MSG = (
    "INVALID_REQUEST: this server is pinned to account A by CAP_DEFAULT_ACCOUNT_ID; "
    "switching to B would be undone by the next call. Change or unset "
    "CAP_DEFAULT_ACCOUNT_ID to use another account."
)


@pytest.mark.parametrize(
    ("tool", "args"),
    [("cap_session_login", {"account_id": "B"}), ("cap_session_switch_account", {"account_id": "B"})],
)
async def test_pinned_default_refuses_other_account(client, fake_app, tool, args):
    from fastmcp.exceptions import ToolError

    fake_app.session.config.cap_default_account_id = "A"
    with pytest.raises(ToolError) as exc:
        await client.call_tool(tool, args)
    assert str(exc.value) == _PIN_MSG
    fake_app.session.login.assert_not_awaited()
    fake_app.session.ensure_logged_in.assert_not_awaited()
    fake_app.session.switch_account.assert_not_awaited()


async def test_pinned_default_allows_the_pinned_account(client, fake_app):
    fake_app.session.config.cap_default_account_id = "A"
    fake_app.session.get_status.return_value = _status("A")
    await client.call_tool("cap_session_login", {"account_id": "A"})
    await client.call_tool("cap_session_switch_account", {"account_id": "A"})
    fake_app.session.switch_account.assert_not_awaited()  # already active: no broker call


async def test_login_blank_account_id_is_not_given(client, fake_app):
    await client.call_tool("cap_session_login", {"account_id": "  "})
    fake_app.session.login.assert_awaited_once_with(force=False, account_id=None)
    fake_app.session.switch_account.assert_not_awaited()


@pytest.mark.parametrize("blank", ["", "   "])
async def test_switch_blank_account_id_is_refused(client, fake_app, blank):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await client.call_tool("cap_session_switch_account", {"account_id": blank})
    assert str(exc.value) == "INVALID_REQUEST: account_id is required."
    fake_app.session.switch_account.assert_not_awaited()


async def test_login_switches_when_restored_session_has_no_account(client, fake_app):
    fake_app.session.get_status.side_effect = [_status(None), _status("B")]
    result = await client.call_tool("cap_session_login", {"account_id": "B"})
    fake_app.session.switch_account.assert_awaited_once_with("B")
    assert result.data["active_account_id"] == "B"


async def test_pin_is_read_from_the_session_config_not_app_config(client, fake_app):
    from fastmcp.exceptions import ToolError

    fake_app.config.cap_default_account_id = None
    fake_app.session.config.cap_default_account_id = "A"
    with pytest.raises(ToolError):
        await client.call_tool("cap_session_switch_account", {"account_id": "B"})


async def test_pin_with_whitespace_still_matches(client, fake_app):
    fake_app.session.config.cap_default_account_id = "A "
    fake_app.session.get_status.return_value = _status("A")
    await client.call_tool("cap_session_login", {"account_id": "A"})


async def test_switch_to_active_account_is_a_noop(client, fake_app):
    fake_app.session.get_status.return_value = _status("P")
    result = await client.call_tool("cap_session_switch_account", {"account_id": "P"})
    fake_app.session.switch_account.assert_not_awaited()
    assert result.data["active_account_id"] == "P"


async def test_login_with_pin_reconciles_reused_session(client, fake_app):
    fake_app.session.config.cap_default_account_id = "P"
    fake_app.session.get_status.side_effect = [_status("X"), _status("P")]

    await client.call_tool("cap_session_login", {})
    fake_app.session.ensure_logged_in.assert_awaited_once()


async def test_login_without_pin_does_not_reconcile(client, fake_app):
    await client.call_tool("cap_session_login", {})
    fake_app.session.ensure_logged_in.assert_not_awaited()
