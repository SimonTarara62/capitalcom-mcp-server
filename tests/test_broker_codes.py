"""Broker answers for an unknown id say in plain words what to do, and a refused call is one
log line, not a traceback (issue 58)."""

import logging

import pytest
from capital_cli.core.errors import ConfirmRequiredError, UpstreamError
from fastmcp.exceptions import ToolError

pytestmark = pytest.mark.asyncio

EPIC = "The broker does not know this EPIC. Find the exact EPIC with cap_market_search."
DEAL_ID = (
    "The broker found no open position (position tools) or working order (order tools) with "
    "this deal id on the active account. A confirmation's dealId is not always the position's "
    "id. List both with cap_trade_positions_list and cap_trade_orders_list."
)
DEAL_REFERENCE = (
    "The broker does not know this deal reference. Pass the dealReference that the execute, "
    "close, cancel or amend call returned."
)
WATCHLIST = "The broker has no watchlist with this id. List them with cap_watchlists_list."
RESOLUTION = (
    "The broker does not accept this resolution. Use MINUTE, MINUTE_5, MINUTE_15, MINUTE_30, "
    "HOUR, HOUR_4, DAY or WEEK."
)

# broker code, HTTP status (both as the demo broker answered on 2 January 2027), the sentence
KNOWN = [
    ("error.not-found.epic", 404, EPIC),
    ("error.not-found.dealId", 404, DEAL_ID),
    ("error.invalid.dealReference", 400, DEAL_REFERENCE),
    ("error.invalid.watchlist", 404, WATCHLIST),
    ("error.invalid.resolution", 400, RESOLUTION),
]


def _upstream(code: str, status: int) -> UpstreamError:
    # The SDK's own text for a broker answer {"errorCode": code}.
    return UpstreamError(
        f"HTTP {status}: {code}", status_code=status, response_body=f'{{"errorCode":"{code}"}}'
    )


async def _error(client, fake_app, exc) -> str:
    fake_app.markets.get.side_effect = exc
    with pytest.raises(ToolError) as caught:
        await client.call_tool("cap_market_get", {"epic": "NOPE"})
    return str(caught.value)


@pytest.mark.parametrize(("code", "status", "sentence"), KNOWN, ids=[k[0] for k in KNOWN])
async def test_a_known_broker_code_keeps_the_code_and_adds_what_to_do(
    client, fake_app, code, status, sentence
):
    text = await _error(client, fake_app, _upstream(code, status))
    assert text == f"UPSTREAM_ERROR: HTTP {status}: {code}. {sentence}"


async def test_another_broker_code_stays_as_the_broker_wrote_it(client, fake_app):
    text = await _error(client, fake_app, _upstream("error.invalid.stoploss.minvalue: 12.5", 400))
    assert text == "UPSTREAM_ERROR: HTTP 400: error.invalid.stoploss.minvalue: 12.5"


async def test_a_known_code_inside_a_longer_broker_text_gets_no_sentence(client, fake_app):
    # Only the whole code counts: a text that merely contains it is not explained.
    text = await _error(client, fake_app, _upstream("error.not-found.epic.group", 404))
    assert text == "UPSTREAM_ERROR: HTTP 404: error.not-found.epic.group"


async def test_a_server_error_with_a_known_code_gets_no_sentence(client, fake_app):
    # A 5xx is not the broker's answer about the id.
    text = await _error(client, fake_app, _upstream("error.not-found.epic", 503))
    assert text == "UPSTREAM_ERROR: HTTP 503: error.not-found.epic"


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def fastmcp_log():
    logger = logging.getLogger("fastmcp.server.server")
    handler = _Records()
    logger.addHandler(handler)
    yield handler.records
    logger.removeHandler(handler)


REFUSALS = {
    "broker": (_upstream("error.not-found.epic", 404), "UPSTREAM_ERROR: HTTP 404: error.not-found.epic"),
    "confirm": (ConfirmRequiredError("Confirmation required"), "CONFIRM_REQUIRED"),
}


@pytest.mark.parametrize("case", list(REFUSALS))
async def test_a_refused_call_is_logged_as_one_line_without_a_traceback(
    client, fake_app, fastmcp_log, case
):
    exc, expected = REFUSALS[case]
    await _error(client, fake_app, exc)
    mine = [r for r in fastmcp_log if "cap_market_get" in r.getMessage()]
    assert len(mine) == 1
    assert mine[0].exc_info is None
    assert expected in mine[0].getMessage()
    assert "\n" not in mine[0].getMessage()


async def test_an_unexpected_error_keeps_its_traceback(client, fake_app, fastmcp_log):
    await _error(client, fake_app, RuntimeError("boom"))
    mine = [r for r in fastmcp_log if "cap_market_get" in r.getMessage()]
    assert len(mine) == 1
    assert mine[0].exc_info is not None


async def test_a_crash_wrapped_as_an_internal_error_keeps_its_traceback(
    client, fake_app, fastmcp_log
):
    # The execute path wraps any crash after a possibly sent order as INTERNAL_ERROR: the
    # traceback is the only record of what broke.
    fake_app.trading.execute_position.side_effect = RuntimeError("boom")
    with pytest.raises(ToolError):
        await client.call_tool("cap_trade_execute_position", {"preview_id": "pv-1", "confirm": True})
    mine = [r for r in fastmcp_log if "cap_trade_execute_position" in r.getMessage()]
    assert len(mine) == 1
    assert mine[0].exc_info is not None
