import pytest

pytestmark = pytest.mark.asyncio


async def test_account_list_adds_active_account(client, fake_app):
    fake_app.accounts.list.return_value = {"accounts": []}
    result = await client.call_tool("cap_account_list", {})
    assert result.data["active_account_id"] == "TEST123"


async def test_preferences_set_maps_hedging_mode(client, fake_app):
    fake_app.accounts.set_preferences.return_value = {"status": "SUCCESS"}
    await client.call_tool(
        "cap_account_preferences_set",
        {"hedging_mode": True, "leverages": {"SHARES": 5}, "confirm": True},
    )
    fake_app.accounts.set_preferences.assert_awaited_once_with(
        hedging=True, leverages={"SHARES": 5}, confirm=True
    )


async def test_demo_topup_passes_confirm(client, fake_app):
    fake_app.accounts.demo_topup.return_value = {"successful": True}
    await client.call_tool("cap_account_demo_topup", {"amount": 1000.0, "confirm": True})
    fake_app.accounts.demo_topup.assert_awaited_once_with(1000.0, confirm=True)


async def test_history_transactions_maps_type(client, fake_app):
    fake_app.accounts.history_transactions.return_value = {"transactions": []}
    await client.call_tool(
        "cap_account_history_transactions", {"last_period": 600, "type": "DEPOSIT"}
    )
    fake_app.accounts.history_transactions.assert_awaited_once_with(
        last_period=600, type_="DEPOSIT", from_date=None, to_date=None
    )


async def test_preferences_set_with_nothing_to_change_is_refused(client, fake_app):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError, match=r"^INVALID_REQUEST: "):
        await client.call_tool("cap_account_preferences_set", {"confirm": True})
    fake_app.session.ensure_logged_in.assert_not_awaited()
    fake_app.accounts.set_preferences.assert_not_awaited()


async def test_preferences_set_sends_hedging_false(client, fake_app):
    fake_app.accounts.set_preferences.return_value = {"status": "SUCCESS"}
    await client.call_tool("cap_account_preferences_set", {"hedging_mode": False, "confirm": True})
    fake_app.accounts.set_preferences.assert_awaited_once_with(
        hedging=False, leverages=None, confirm=True
    )


async def test_preferences_set_empty_leverages_alone_is_refused(client, fake_app):
    from fastmcp.exceptions import ToolError

    with pytest.raises(ToolError, match=r"^INVALID_REQUEST: "):
        await client.call_tool("cap_account_preferences_set", {"leverages": {}, "confirm": True})
    fake_app.accounts.set_preferences.assert_not_awaited()
