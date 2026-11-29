"""An order amend never silently drops a stop or take-profit the order holds as a distance."""

from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio


def _trading_on(fake_app, **config):
    settings = {"cap_allow_trading": True, "cap_dry_run": False, "cap_require_explicit_confirm": True}
    fake_app.risk_engine = SimpleNamespace(config=SimpleNamespace(**{**settings, **config}))


def _orders(fake_app, **order):
    data = {"dealId": "o1", "orderLevel": 90000.0, "timeInForce": "GOOD_TILL_CANCELLED", **order}
    fake_app.trading.list_orders.return_value = {
        "workingOrders": [
            {"workingOrderData": {"dealId": "other", "stopDistance": 5.0}},
            {"workingOrderData": data, "marketData": {"epic": "BTCUSD"}},
        ]
    }
    fake_app.trading.amend_order.return_value = {"dealReference": "o_9"}


async def _amend(client, **args):
    return await client.call_tool("cap_trade_orders_amend", {"deal_id": "o1", "confirm": True, **args})


async def test_level_only_amend_of_a_distance_stop_is_refused(client, fake_app):
    """Re-test N2: the listed order had stopDistance -2000 and profitDistance 4000."""
    _trading_on(fake_app)
    _orders(fake_app, stopDistance=-2000.0, profitDistance=4000.0)
    with pytest.raises(ToolError) as exc:
        await _amend(client, level=91000.0)
    assert str(exc.value) == (
        "INVALID_REQUEST: this order's stop is set as a distance (2000.0), which an amend would "
        "remove. Pass stop_distance again, or remove_stop=true."
    )
    fake_app.trading.amend_order.assert_not_awaited()
    fake_app.trading.list_orders.assert_awaited_once()


async def test_distance_take_profit_is_refused_when_only_the_stop_changes(client, fake_app):
    _trading_on(fake_app)
    _orders(fake_app, stopLevel=88000.0, profitDistance=4000.0)
    with pytest.raises(ToolError) as exc:
        await _amend(client, stop_level=87000.0)
    assert str(exc.value) == (
        "INVALID_REQUEST: this order's take-profit is set as a distance (4000.0), which an amend "
        "would remove. Pass profit_distance again, or remove_profit=true."
    )
    fake_app.trading.amend_order.assert_not_awaited()


async def test_restated_distances_pass_through(client, fake_app):
    _trading_on(fake_app)
    _orders(fake_app, stopDistance=-2000.0, profitDistance=4000.0)
    await _amend(client, level=91000.0, stop_distance=2000.0, profit_distance=4000.0)
    fake_app.trading.amend_order.assert_awaited_once()
    assert fake_app.trading.amend_order.call_args.kwargs["body"] == {
        "level": 91000.0, "stopDistance": 2000.0, "profitDistance": 4000.0,
    }  # fmt: skip


async def test_removing_the_distance_sides_passes_through(client, fake_app):
    _trading_on(fake_app)
    _orders(fake_app, stopDistance=-2000.0, profitDistance=4000.0)
    await _amend(client, level=91000.0, remove_stop=True, remove_profit=True)
    fake_app.trading.amend_order.assert_awaited_once()


async def test_level_based_stop_and_target_are_unchanged(client, fake_app):
    _trading_on(fake_app)
    _orders(fake_app, stopLevel=88000.0, profitLevel=95000.0)
    await _amend(client, level=91000.0)
    fake_app.trading.amend_order.assert_awaited_once()


async def test_order_with_no_stop_or_target_is_unchanged(client, fake_app):
    _trading_on(fake_app)
    _orders(fake_app)
    await _amend(client, level=91000.0)
    fake_app.trading.amend_order.assert_awaited_once()


async def test_unknown_order_is_left_to_the_sdk_not_found(client, fake_app):
    from capital_cli.core.errors import CapitalCLIError, ErrorCode

    _trading_on(fake_app)
    _orders(fake_app, stopDistance=10.0)
    fake_app.trading.amend_order.side_effect = CapitalCLIError(
        ErrorCode.NOT_FOUND, "Working order nope not found."
    )
    with pytest.raises(ToolError, match="^NOT_FOUND: Working order nope not found"):
        await client.call_tool("cap_trade_orders_amend", {"deal_id": "nope", "level": 1.0, "confirm": True})


@pytest.mark.parametrize(
    "config,confirm",
    [({"cap_allow_trading": False}, True), ({"cap_dry_run": True}, True), ({}, False)],
)
async def test_sdk_guards_come_first_without_an_extra_read(client, fake_app, config, confirm):
    _trading_on(fake_app, **config)
    _orders(fake_app, stopDistance=-2000.0)
    await client.call_tool(
        "cap_trade_orders_amend", {"deal_id": "o1", "level": 91000.0, "confirm": confirm}
    )
    fake_app.trading.list_orders.assert_not_awaited()
    fake_app.trading.amend_order.assert_awaited_once()  # the SDK raises its own refusal


async def test_both_sides_touched_needs_no_read(client, fake_app):
    _trading_on(fake_app)
    _orders(fake_app, stopDistance=-2000.0)
    await _amend(client, stop_level=1.0, remove_profit=True)
    fake_app.trading.list_orders.assert_not_awaited()
