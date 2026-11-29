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
