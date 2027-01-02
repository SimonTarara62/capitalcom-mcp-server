"""MCP server for the Capital.com Open API — a thin FastMCP layer over the
capital_cli SDK (capital_cli.sdk.CapitalComApp). All broker logic lives in the
SDK; this module only maps MCP tools/resources/prompts onto SDK calls.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from capital_cli.core.errors import CapitalCLIError, ErrorCode
from capital_cli.core.models import (
    Direction,
    PreviewPositionRequest,
    PreviewWorkingOrderRequest,
    WorkingOrderType,
)
from capital_cli.services.confirmations import get_confirmation, wait_for_confirmation
from fastmcp import FastMCP
from fastmcp.exceptions import PromptError, ToolError
from fastmcp.exceptions import ValidationError as FastMCPValidationError
from fastmcp.server.middleware import Middleware
from mcp.types import ToolAnnotations
from pydantic import BeforeValidator, Field, ValidationError

from . import __version__
from .context import get_app, lifespan
from .error_codes import all_error_codes
from .serialization import preview_to_dict
from .shaping import (
    BUNDLE_MARKER,
    DEFAULT_STREAM_DURATION_S,
    MAX_ALERT_RESULTS,
    MAX_STREAM_DURATION_S,
    bundle_error,
    compact_candles,
    invalid_duration,
    named_settings,
    plain_decimals,
    position_deal_id,
    require_changes,
    require_exclusive_inputs,
    require_positive_size,
    setting_hint,
    short_repr,
    upper_case,
    with_account,
)

_PRICE_FORMATS = ("compact", "full")
_MAX_CANDLES = 1000
# The only date form the broker's price history accepts (a bare date is refused). A trailing
# Z and fractional seconds are accepted and dropped: group 1 is what the broker is sent.
_BROKER_DATE = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]+)?Z?", re.ASCII
)

logger = logging.getLogger(__name__)

# The `instructions` are sent to the client/agent as the server's usage guide:
# how to pick the right tool and the mandatory order of operations.
INSTRUCTIONS = """\
Unofficial Capital.com trading + market-data server (built on the capitalcom-cli SDK).

WHAT YOU CAN DO
- Markets: cap_market_search (find an EPIC by name) -> cap_market_get (dealing
  rules, min/max size, current bid/offer) -> cap_market_prices (historical OHLC)
  / cap_market_sentiment (long-vs-short %) / cap_market_navigation_root +
  cap_market_navigation_node (browse the category tree).
- Account: cap_account_list, cap_account_preferences_get/set,
  cap_account_history_activity/transactions, cap_account_demo_topup (demo only),
  cap_session_switch_account (change the active account).
- Watchlists: cap_watchlists_list/get/create/add_market/remove_market/delete.
- Positions/orders (read): cap_trade_positions_list/get, cap_trade_orders_list.
- cap_market_prices returns 50 compact candles by default (format="full" for
  the bid/ask candles).
- Live data (WebSocket; needs CAP_WS_ENABLED, in the Claude Desktop extension Live
  streaming; streams default to 30 s, max 600 s): cap_stream_prices (ticks),
  cap_stream_candles (OHLC bars), cap_stream_alerts (price-level crossings),
  cap_stream_portfolio (open positions with prices and P&L).

HOW TO TRADE — ALWAYS TWO PHASES, NEVER SKIP THE PREVIEW
1. PREVIEW (no side effects): cap_trade_preview_position (market order) or
   cap_trade_preview_working_order (pending LIMIT/STOP). Read the returned
   `checks` / `all_checks_passed`. If all_checks_passed is false, DO NOT execute
   — fix size/stops or stop and tell the user why.
2. EXECUTE only a passing preview, by its preview_id: cap_trade_execute_position
   / cap_trade_execute_working_order with confirm=true. Previews expire after
   ~120s — re-preview if stale. A preview can be executed once by default
   (CAP_PREVIEW_REUSE); to trade again, create a new preview.
3. MANAGE: cap_trade_positions_amend / cap_trade_orders_amend to change
   stops/limits/level; cap_trade_positions_close / cap_trade_orders_cancel to
   exit. All mutations need confirm=true.
4. CONFIRM: execute/close/cancel can wait for confirmation (wait_for_confirm).
   To poll separately use cap_trade_confirm_get (one-shot) or
   cap_trade_confirm_wait (until ACCEPTED/REJECTED). A {"status":"TIMEOUT"}
   result means the request was sent and its outcome is unknown; reconcile with
   cap_trade_positions_list / cap_trade_orders_list before retrying. If the
   confirmation could not be read, confirmation.error says why. An execute error
   that says the order may have been sent: check those two lists first. Never
   blindly re-run an execute/close/cancel on TIMEOUT (there is no broker
   idempotency key). A 429 or 4xx on the request itself, or bad input, was
   refused and changed nothing.

SAFETY (enforced server-side by the SDK risk engine — do not try to bypass)
- Trading is OFF unless CAP_ALLOW_TRADING=true AND the EPIC is in
  CAP_ALLOWED_EPICS (or "ALL"). Size, open-position, and daily-order caps apply.
- Inspect the live policy via the resources cap://status, cap://risk-policy,
  cap://allowed-epics before proposing a trade.
- Prefer the demo environment (CAP_ENV=demo) until a workflow is proven.
"""

mcp = FastMCP(
    "Capital.com MCP (unofficial)",
    instructions=INSTRUCTIONS,
    version=__version__,
    lifespan=lifespan,
)


_CONFIRM_REQUIRED_MESSAGE = "Explicit confirmation required: call the tool again with confirm=true."


def _hinted(message: str, *, scan: str | None = None) -> str:
    """`message` with the setting hint for this install (bundle form field, live warning).

    Setting names are looked for in `scan` (default `message`): only server-authored text.
    """
    if not named_settings(message if scan is None else scan):
        return message
    try:
        environment = get_app().config.cap_env.value
    except Exception:  # noqa: BLE001 - no app (e.g. CONFIG_INVALID): read the setting itself
        # Only a value other than demo counts as live, so a demo user is not told it is real
        # money; an unreadable value still warns as for live.
        environment = os.environ.get("CAP_ENV", "demo").strip().lower()
    return setting_hint(
        message,
        in_bundle=os.environ.get(BUNDLE_MARKER) == "1",
        live=environment != "demo",
        scan=scan,
    )


# Preview checks whose message quotes caller input (the EPIC), so a setting name in it
# says nothing about a setting. Their hint is decided by rule: the setting the check enforces.
_CALLER_TEXT_CHECKS = {"epic_allowed": "CAP_ALLOWED_EPICS"}

# SDK refusals whose whole text the SDK writes itself, so the settings it names are scanned.
_HINTED_CODES = frozenset(
    {ErrorCode.RISK_LIMIT, ErrorCode.STREAMING_DISABLED, ErrorCode.TRADING_DISABLED,
     ErrorCode.CONFIG_INVALID}
)  # fmt: skip


# A broker rate limit (RATE_LIMITED) reads: the SDK's text up to and including this sentence
# (added once when the SDK's text lacks it), then exactly one sentence that fits the call. The
# SDK's own closing "Wait before sending the request again." is dropped: the order sentences
# say what to do instead.
_RATE_LIMIT_REACHED = "The broker's rate limit was reached."
_SDK_RATE_LIMIT_WAIT = "Wait before sending the request again."
# Read tools, and any call known not to have been sent.
_RATE_LIMITED_SENTENCE = "Nothing was sent again; wait before trying again."

# The broker's answers for an id it does not know (HTTP 4xx, the whole error code), and what a
# caller can do about each. The broker's code stays in the message; the sentence follows it.
_BROKER_CODE_SENTENCES = {
    "error.not-found.epic": (
        "The broker does not know this EPIC. Find the exact EPIC with cap_market_search."
    ),
    "error.not-found.dealId": (
        "The broker found no open position (position tools) or working order (order tools) with "
        "this deal id on the active account. A confirmation's dealId is not always the position's "
        "id. List both with cap_trade_positions_list and cap_trade_orders_list."
    ),
    "error.invalid.dealReference": (
        "The broker does not know this deal reference. Pass the dealReference that the execute, "
        "close, cancel or amend call returned."
    ),
    "error.invalid.watchlist": (
        "The broker has no watchlist with this id. List them with cap_watchlists_list."
    ),
    "error.invalid.resolution": (
        "The broker does not accept this resolution. Use MINUTE, MINUTE_5, MINUTE_15, MINUTE_30, "
        "HOUR, HOUR_4, DAY or WEEK."
    ),
}
_BROKER_ANSWER = re.compile(r"HTTP 4[0-9]{2}: (\S+)", re.ASCII)

# Appended when the execute error arrived after the order had been sent to the broker.
_ORDER_SENT_SENTENCE = (
    "The order was sent before this error. Do not send it again; check "
    "cap_trade_positions_list and cap_trade_orders_list."
)
# For close/cancel/amend whose request got no clear answer (the SDK's error carried its "may
# have processed" sentence): this one names the tools that show the outcome.
_MAY_BE_PROCESSED_SENTENCE = (
    "The request may already have been processed; check cap_trade_positions_list and "
    "cap_trade_orders_list before repeating it."
)
# For an execute whose order may or may not have reached the broker.
_ORDER_MAYBE_SENT_SENTENCE = (
    "The order may have been sent before this error. Do not send it again before checking "
    "cap_trade_positions_list and cap_trade_orders_list."
)
# The SDK's closing sentence on a request that changes something and got no clear answer
# (timeout, dropped connection, HTTP 3xx or 5xx). Execute, close, cancel and amend say the server's own
# sentence instead; every other tool keeps this one, said once, at the end of the text.
_SDK_MAY_BE_PROCESSED = (
    "The broker may have processed this request: check the current state before repeating it."
)
_SENT_MARK = "mcp_order_sent"  # True: proven by a consumed preview; "maybe": cannot be known
_TRADING_MARK = "mcp_trading_request"  # set on SDK errors of close, cancel and amend


def _check_scan(check: Any, message: Any) -> str:
    """The text a failed preview check contributes to the hint scan."""
    return _CALLER_TEXT_CHECKS.get(check, str(message))


def _error_message(exc: BaseException) -> str:
    """The text of `exc` for a client, with the setting hint where the SDK names a setting.

    Only refusals whose text the SDK writes itself are hinted (limits, failed preview checks,
    trading off, streaming off, an invalid configuration); a refusal over the allowlist is
    hinted by rule. Broker errors and validation errors quote outside text.
    """
    return plain_decimals(_sdk_error_message(exc))


def _sdk_error_message(exc: BaseException) -> str:
    """The client text of `exc`, ending with the one closing sentence that fits.

    In order: an execute error marked sent or maybe sent ends with the order sentence; an error
    that carried the SDK's "may have processed" sentence ends with this server's sentence on
    close, cancel and amend, and with the SDK's own sentence on every other tool (also when the
    code is RATE_LIMITED); a RATE_LIMITED error without it says nothing was sent again; a
    broker answer for an unknown id (_BROKER_CODE_SENTENCES) says what to do.
    """
    # The appended sentences come after _sdk_text, so they are never scanned for a hint.
    text = _sdk_text(exc)
    sent = getattr(exc, _SENT_MARK, False)
    if sent:
        return _append(text, _ORDER_SENT_SENTENCE if sent is True else _ORDER_MAYBE_SENT_SENTENCE)
    if isinstance(exc, CapitalCLIError):
        if _strip_sdk_may_be_processed(exc.message)[1]:
            # A request that changes something got no clear answer.
            trading = getattr(exc, _TRADING_MARK, False)
            return _append(text, _MAY_BE_PROCESSED_SENTENCE if trading else _SDK_MAY_BE_PROCESSED)
        if exc.code == ErrorCode.RATE_LIMITED:
            return _append(text, _RATE_LIMITED_SENTENCE)
        if exc.code == ErrorCode.UPSTREAM_ERROR and (answer := _BROKER_ANSWER.fullmatch(text)):
            sentence = _BROKER_CODE_SENTENCES.get(answer[1])
            if sentence is not None:
                return _append(text, sentence)
    return text


def _strip_sdk_may_be_processed(text: str) -> tuple[str, bool]:
    """`text` without the SDK's closing "may have processed" sentence, and whether it was there."""
    stripped = text.rstrip()
    if not stripped.endswith(_SDK_MAY_BE_PROCESSED):
        return text, False
    return stripped[: -len(_SDK_MAY_BE_PROCESSED)].rstrip(), True


def _append(text: str, sentence: str) -> str:
    """`text` then `sentence`, with a full stop first when `text` does not end a sentence."""
    text = text.rstrip()
    if text and not text.endswith((".", "!", "?")):
        text += "."
    return f"{text} {sentence}" if text else sentence


def _rate_limited_text(message: str) -> str:
    """The SDK's rate-limit text, ending with the rate-limit sentence (said once)."""
    text = message.strip()
    if text.endswith(_SDK_RATE_LIMIT_WAIT):
        text = text[: -len(_SDK_RATE_LIMIT_WAIT)].rstrip()
    if _RATE_LIMIT_REACHED not in text:
        text = _append(text, _RATE_LIMIT_REACHED)
    return text


def _sdk_text(exc: BaseException) -> str:
    """The SDK's text for `exc` without its closing "may have processed" sentence: the caller
    (`_sdk_error_message`) appends the sentence that fits, the SDK's own one included, so it is
    said once, at the end, and never sits before a setting hint."""
    if not isinstance(exc, CapitalCLIError):
        return str(exc)
    message = _strip_sdk_may_be_processed(exc.message)[0]
    if exc.code == ErrorCode.PREVIEW_CHECKS_FAILED:
        failed = exc.details.get("failed_checks") if isinstance(exc.details, dict) else None
        scan = " ".join(
            _check_scan(f.get("check"), f.get("message", ""))
            for f in failed or []
            if isinstance(f, dict)
        )
        return _hinted(message, scan=scan)
    if exc.code == ErrorCode.EPIC_NOT_ALLOWED:
        return _hinted(message, scan="CAP_ALLOWED_EPICS")
    if exc.code in _HINTED_CODES:
        return _hinted(message)
    if exc.code == ErrorCode.RATE_LIMITED:
        return _rate_limited_text(message)
    return message


def _error_code(exc: BaseException) -> str:
    """The SDK error code of `exc`; INTERNAL_ERROR when it is not an SDK error."""
    return exc.code if isinstance(exc, CapitalCLIError) else "INTERNAL_ERROR"


def _invalid_arguments(exc: BaseException, arguments: dict[str, Any] | None) -> str | None:
    """A short text for FastMCP's own argument-validation failure, else None.

    FastMCP reports pydantic's multi-line text without a code; clients need the code
    and, for enums, the valid values (e.g. "direction must be BUY or SELL (got 'LONG').").
    Only the validation of the call itself matches (its pydantic title is ``call[tool]``):
    a ValidationError raised inside a tool body stays an ordinary tool error.
    """
    cause = exc if isinstance(exc, ValidationError) else exc.__cause__
    if not isinstance(cause, ValidationError) or not cause.title.startswith("call["):
        return None
    sent = arguments or {}
    parts = []
    for err in cause.errors():
        name = ".".join(str(p) for p in err["loc"]) or "arguments"
        shown = sent[err["loc"][0]] if err["loc"] and err["loc"][0] in sent else err["input"]
        expected = (err.get("ctx") or {}).get("expected")
        if err["type"] == "literal_error" and expected:
            parts.append(f"{name} must be {expected.replace(chr(39), '')} (got {short_repr(shown)}).")
        elif name == "size":
            parts.append("size must be a positive number.")
        else:
            parts.append(f"{name}: {err['msg']}.")
    return " ".join(parts)


class _SdkErrorCodes(Middleware):
    """Put the SDK's machine-readable error code in front of the message.

    FastMCP reports only str(exc) to the client, which drops the SDK's `code`
    (e.g. PREVIEW_ALREADY_USED); agents key their recovery on that code. A bundle form
    problem (see shaping.bundle_error) refuses every call before the tool runs.
    """

    async def on_call_tool(self, context, call_next):
        if (problem := bundle_error()) is not None:
            # The bundle's install form has a problem: nothing runs, every call reports it.
            raise ToolError(f"CONFIG_INVALID: {problem}")
        try:
            return await call_next(context)
        except Exception as exc:
            invalid = _invalid_arguments(exc, getattr(context.message, "arguments", None))
            if invalid is not None:
                raise ToolError(f"INVALID_REQUEST: {invalid}") from exc
            sdk = exc if isinstance(exc, CapitalCLIError) else exc.__cause__
            if isinstance(sdk, CapitalCLIError):
                message = _error_message(sdk)
                if sdk.code == ErrorCode.CONFIRM_REQUIRED:
                    # The SDK text is neutral; tool callers need the parameter to pass.
                    message = _CONFIRM_REQUIRED_MESSAGE
                raise ToolError(f"{sdk.code}: {message}") from sdk
            raise


_NUMBER_ARGUMENT = re.compile(
    r"Could not convert argument '(?P<name>[^']+)' with value .* to expected type (?:int|float)\. ",
    re.DOTALL,
)


class _PromptNumberErrors(Middleware):
    """Name a numeric prompt argument that is not a number, instead of FastMCP's raw text."""

    async def on_get_prompt(self, context, call_next):
        try:
            return await call_next(context)
        except FastMCPValidationError as exc:
            match = _NUMBER_ARGUMENT.match(str(exc))
            if match is None:
                raise
            name = match["name"]
            example = 1 if "percent" in name else 30 if ("minutes" in name or "duration" in name) else 100
            raise PromptError(
                f"INVALID_REQUEST: {name} must be a number, for example {example}."
            ) from None


class _OneLineRefusals(logging.Filter):
    """Log an SDK error under a tool, resource or prompt as one line with its code, without a
    traceback.

    FastMCP logs every exception a tool raises with a traceback before the middleware above
    turns it into a coded error. An SDK error is a refusal or a broker answer, not a crash: a
    traceback for each filled the client's log. Any other exception keeps its traceback, and
    so does INTERNAL_ERROR, which the execute path also uses to wrap a crash after an order
    may have been sent.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        if isinstance(exc, CapitalCLIError) and exc.code != ErrorCode.INTERNAL_ERROR:
            text = " ".join(str(exc.message).split())
            record.msg = f"{record.getMessage()}: {exc.code}: {text}"
            record.args = None
            record.exc_info = None
            record.exc_text = None
        return True


# The logger FastMCP's server logs a failed tool call with.
logging.getLogger("fastmcp.server.server").addFilter(_OneLineRefusals())

mcp.add_middleware(_SdkErrorCodes())
mcp.add_middleware(_PromptNumberErrors())


def _version() -> str:
    from capital_mcp import __version__

    return __version__


# Tool behaviour hints (MCP ToolAnnotations). Every tool sets all four explicitly.
_READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
_READ_ONLY_LOCAL = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
_STATE_CHANGE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
_STATE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
_DESTRUCTIVE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)


# Parameter descriptions shared by several tools. Annotated[..., Field(description=...)]
# adds a `description` to the parameter's JSON schema and changes nothing else in it.
Confirm = Annotated[
    bool,
    Field(
        description=(
            "Must be true to perform the action; false (default) refuses with CONFIRM_REQUIRED."
        )
    ),
]
# EPICs are upper-cased (and trimmed) before use: the allowlist compares without case, the
# broker does not (a lower-case EPIC passed the allowlist, then failed with a 404).
_EpicText = Annotated[str, BeforeValidator(upper_case)]
Epic = Annotated[
    _EpicText, Field(description="Instrument identifier (EPIC) from cap_market_search, e.g. GOLD.")
]
Epics = Annotated[
    list[_EpicText],
    Field(description="1 to 40 instrument identifiers (EPICs) from cap_market_search, e.g. [\"GOLD\"]."),
]
WaitForConfirm = Annotated[
    bool,
    Field(
        description=(
            "Wait for the broker's deal confirmation before returning (default true); "
            "the result's confirmation.status is then ACCEPTED, REJECTED or TIMEOUT."
        )
    ),
]
ConfirmTimeout = Annotated[
    float,
    Field(
        description=(
            "Seconds to wait for the confirmation (default 15). TIMEOUT does not mean the "
            "request failed; reconcile before retrying."
        )
    ),
]
PositionDealId = Annotated[
    str, Field(description="Deal id of an open position, from cap_trade_positions_list.")
]
OrderDealId = Annotated[
    str, Field(description="Deal id of a working order, from cap_trade_orders_list.")
]
WatchlistId = Annotated[str, Field(description="Watchlist id from cap_watchlists_list.")]
StreamDuration = Annotated[
    float, Field(description="How long to stream, in seconds: 1 to 600 (default 30).")
]
_ISO_DATE = (
    "UTC, YYYY-MM-DDTHH:MM:SS, e.g. 2026-11-01T00:00:00 (a trailing Z and fractional seconds "
    "are dropped; a bare date is refused)."
)
FromDate = Annotated[str | None, Field(description=f"Start of the period, {_ISO_DATE}")]
ToDate = Annotated[str | None, Field(description=f"End of the period, {_ISO_DATE}")]
_UTC_DATE = "ISO 8601 date-time read as UTC (a bare date is midnight), e.g. 2026-11-01T00:00:00."
HistoryFrom = Annotated[str | None, Field(description=f"Start of the period, {_UTC_DATE}")]
HistoryTo = Annotated[
    str | None,
    Field(description=f"End of the period, {_UTC_DATE} A date in the future counts as now."),
]
LastPeriod = Annotated[
    int,
    Field(
        description=(
            "Look-back window in seconds ending now (default 600, at most 86400); ignored "
            "when from_date or to_date is given. Use from_date/to_date for older periods."
        )
    ),
]
GuaranteedStop = Annotated[
    bool,
    Field(description="true asks the broker for a guaranteed stop (set a stop with it)."),
]
TrailingStop = Annotated[
    bool,
    Field(description="true makes the stop a trailing stop; give the stop as stop_distance."),
]
StopLevel = Annotated[
    float | None,
    Field(description="Stop-loss price level. Alternative to stop_distance and stop_amount."),
]
StopDistance = Annotated[
    float | None,
    Field(
        description=(
            "Stop-loss distance from the current price, in price units. "
            "Alternative to stop_level and stop_amount."
        )
    ),
]
StopAmount = Annotated[
    float | None,
    Field(
        description=(
            "Stop-loss given as the loss amount in the account currency. "
            "Alternative to stop_level and stop_distance."
        )
    ),
]
ProfitLevel = Annotated[
    float | None,
    Field(description="Take-profit price level. Alternative to profit_distance and profit_amount."),
]
ProfitDistance = Annotated[
    float | None,
    Field(
        description=(
            "Take-profit distance from the current price, in price units. "
            "Alternative to profit_level and profit_amount."
        )
    ),
]
ProfitAmount = Annotated[
    float | None,
    Field(
        description=(
            "Take-profit given as the profit amount in the account currency. "
            "Alternative to profit_level and profit_distance."
        )
    ),
]
Direction_ = Annotated[
    Literal["BUY", "SELL"],
    BeforeValidator(upper_case),
    Field(description="BUY or SELL (lower case is accepted)."),
]
OrderType_ = Annotated[
    Literal["LIMIT", "STOP"],
    BeforeValidator(upper_case),
    Field(description="LIMIT or STOP (lower case is accepted)."),
]
Size = Annotated[
    float,
    Field(
        description=(
            "Deal size in the instrument's units; must be within the market's min/max deal "
            "size and a multiple of its size increment (see cap_market_get)."
        )
    ),
]
RemoveStop = Annotated[
    bool,
    Field(description="true removes the stop-loss; cannot be combined with a new stop_level or stop_distance."),
]
PositionRemoveStop = Annotated[
    bool,
    Field(
        description=(
            "true removes the stop-loss; cannot be combined with a new stop_level or "
            "stop_distance, nor with guaranteed_stop or trailing_stop."
        )
    ),
]
RemoveProfit = Annotated[
    bool,
    Field(description="true removes the take-profit; cannot be combined with a new profit_level or profit_distance."),
]
GoodTillDate = Annotated[
    str | None,
    Field(description="Optional expiry date-time in UTC, ISO 8601, e.g. 2026-12-31T23:59:00."),
]


# ============================================================
# Session tools
# ============================================================


@mcp.tool(title="Get session status", annotations=_READ_ONLY_LOCAL)
async def cap_session_status() -> dict[str, Any]:
    """Show the local session state: environment (demo/live), whether logged in, the active
    account id and an estimate of the seconds until the session token expires. Local only: it
    makes no broker call and never logs in. Use cap_session_login to start a session; the other
    tools log in on their own when needed."""
    return get_app().session.get_status().model_dump()


def _pinned_account(app: Any) -> str | None:
    """The CAP_DEFAULT_ACCOUNT_ID the SDK session itself reconciles to, whitespace stripped."""
    config = getattr(app.session, "config", None) or app.config
    pinned = getattr(config, "cap_default_account_id", None)
    return (str(pinned).strip() or None) if pinned else None


def _refuse_pinned_account(app: Any, requested: str) -> None:
    """Refuse a switch that CAP_DEFAULT_ACCOUNT_ID would undo on the next call."""
    pinned = _pinned_account(app)
    if pinned and pinned != requested:
        message = (
            f"This server is pinned to account {pinned} by "
            f"CAP_DEFAULT_ACCOUNT_ID; switching to {requested} would be undone by the next "
            "call. Change or unset CAP_DEFAULT_ACCOUNT_ID to use another account."
        )
        raise ToolError(f"INVALID_REQUEST: {_hinted(message, scan='CAP_DEFAULT_ACCOUNT_ID')}")


@mcp.tool(title="Log in", annotations=_STATE_CHANGE)
async def cap_session_login(
    force: Annotated[
        bool, Field(description="Log in again even if the current session is still valid (default false).")
    ] = False,
    account_id: Annotated[
        str | None,
        Field(
            description=(
                "Account to make active after login (ids from cap_account_list); "
                "applied to a reused session too."
            )
        ),
    ] = None,
) -> dict[str, Any]:
    """Log in to Capital.com with the credentials configured on the server, or confirm that the
    current session is still valid. Rarely needed: the other tools log in on demand. With
    account_id the session ends on that account, whether it is a new login or a reused session
    (cap_session_switch_account does the same switch alone) and stays on it when the session
    is renewed later; an account set with CAP_DEFAULT_ACCOUNT_ID takes precedence.
    Refused when the server is pinned to a different account by CAP_DEFAULT_ACCOUNT_ID. Returns
    the broker's login response plus active_account_id."""
    app = get_app()
    account_id = (account_id or "").strip() or None
    if account_id is not None:
        _refuse_pinned_account(app, account_id)
    data = await app.session.login(force=force, account_id=account_id)
    if account_id is None and _pinned_account(app):
        # A reused session skips the pin; ensure_logged_in reconciles it.
        await app.session.ensure_logged_in()
    active = app.session.get_status().account_id
    if account_id is not None and str(active) != str(account_id):
        # A reused session skips the account step of login; switch explicitly.
        await app.session.switch_account(account_id)
        active = app.session.get_status().account_id
    data["active_account_id"] = active
    return data


@mcp.tool(title="Ping session", annotations=_READ_ONLY)
async def cap_session_ping() -> dict[str, Any]:
    """Ping the broker to keep the current session alive and extend its timeout; logs in first
    if there is no session. Use it during long pauses between calls. cap_session_status shows
    the local session state without calling the broker."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.session.ping()


@mcp.tool(title="Log out", annotations=_STATE_IDEMPOTENT)
async def cap_session_logout() -> dict[str, str]:
    """End the broker session and clear the stored session tokens; does nothing when not logged
    in. Any later tool call logs in again with the configured credentials, so this does not lock
    the server."""
    await get_app().session.logout()
    return {"message": "Logged out successfully"}


@mcp.tool(title="Switch account", annotations=_STATE_IDEMPOTENT)
async def cap_session_switch_account(
    account_id: Annotated[str, Field(description="Target account id, as listed by cap_account_list.")],
) -> dict[str, Any]:
    """Make another account on the same login the active one (balances, positions and trades
    then refer to it). A switch to another account is kept when the session is renewed (a new
    login after about 10 minutes idle or on expiry); set CAP_DEFAULT_ACCOUNT_ID to fix one
    account in the configuration. Trade results carry an account marker to check. Find ids with
    cap_account_list; cap_session_login with account_id does the same. Refused when the server
    is pinned to a different account by CAP_DEFAULT_ACCOUNT_ID. Returns the broker response
    plus active_account_id."""
    app = get_app()
    account_id = account_id.strip()
    if not account_id:
        raise ToolError("INVALID_REQUEST: account_id is required.")
    _refuse_pinned_account(app, account_id)
    await app.session.ensure_logged_in()
    active = app.session.get_status().account_id
    if active is not None and str(active) == account_id:
        # Already active: the broker may reject a switch to the current account.
        return {"active_account_id": active}
    data = await app.session.switch_account(account_id)
    data["active_account_id"] = app.session.get_status().account_id
    return data


# ============================================================
# Market data tools
# ============================================================


@mcp.tool(title="Search markets", annotations=_READ_ONLY)
async def cap_market_search(
    search_term: Annotated[
        str | None,
        Field(description="Free-text name or keyword, e.g. gold or Tesla. Omit when using epics."),
    ] = None,
    epics: Annotated[
        list[_EpicText] | None,
        Field(description="Exact EPICs to look up, e.g. [\"GOLD\", \"SILVER\"]."),
    ] = None,
    limit: Annotated[
        int,
        Field(description="Maximum number of markets to return (default 50), applied after the broker responds."),
    ] = 50,
) -> dict[str, Any]:
    """Find markets by name or keyword (e.g. "gold", "Apple"), or look up exact EPICs, and get
    the broker's market records, each with its EPIC and instrument name. Start here to get the
    EPIC that the other market and trading tools need, then use cap_market_get for dealing
    rules. Give search_term or epics (more than 50 EPICs are split into several requests); with
    neither it is refused with INVALID_REQUEST. The
    search tool runs the same lookup for clients that require that name. Read-only."""
    if not (search_term and search_term.strip()) and not epics:
        raise ToolError("INVALID_REQUEST: Give search_term or epics.")
    app = get_app()
    await app.session.ensure_logged_in()
    epics_param = ",".join(epics) if epics else None
    return await app.markets.search(search_term, epics=epics_param, limit=limit)


@mcp.tool(title="Get market details", annotations=_READ_ONLY)
async def cap_market_get(epic: Epic) -> dict[str, Any]:
    """Get the full details of one market by EPIC: instrument data, dealing rules (min/max deal
    size, size increment, stop distances) and a snapshot with the current bid/offer and market
    status. Use it before a preview to pick a valid size and stops; use cap_market_search when
    you only know the name and cap_market_prices for history. The fetch tool returns the same
    market details wrapped in the document shape that client expects. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.markets.get(epic)


@mcp.tool(title="Browse market categories", annotations=_READ_ONLY)
async def cap_market_navigation_root() -> dict[str, Any]:
    """List the top-level market categories (such as commodities, indices or shares) with their
    node ids. Use it to browse when you do not know a market's name, then open a category with
    cap_market_navigation_node. To find a market by name, cap_market_search is quicker.
    Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.markets.navigation_root()


@mcp.tool(title="Browse market category", annotations=_READ_ONLY)
async def cap_market_navigation_node(
    node_id: Annotated[
        str,
        Field(
            description=(
                "Category node id from cap_market_navigation_root or from a previous "
                "cap_market_navigation_node result."
            )
        ),
    ],
) -> dict[str, Any]:
    """List what sits under one market category: its sub-categories (with node ids) and/or the
    markets in it (with EPICs). Take node_id from cap_market_navigation_root or from an earlier
    call to this tool, and repeat to walk down the tree. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.markets.navigation_node(node_id)


@mcp.tool(title="Get historical prices", annotations=_READ_ONLY)
async def cap_market_prices(
    epic: Epic,
    resolution: Annotated[
        str,
        Field(
            description=(
                "Candle size: MINUTE, MINUTE_5, MINUTE_15, MINUTE_30, HOUR, HOUR_4, DAY or WEEK "
                "(default MINUTE_15)."
            )
        ),
    ] = "MINUTE_15",
    max: Annotated[
        int, Field(description="Maximum number of candles: 1 to 1000 (default 50).")
    ] = 50,
    from_date: FromDate = None,
    to_date: ToDate = None,
    format: Annotated[  # noqa: A002 - public parameter name
        Literal["compact", "full"],
        Field(
            description=(
                "compact (default): mid-price columns t,o,h,l,c,v; "
                "full: the broker's complete bid/ask candles."
            )
        ),
    ] = "compact",
) -> dict[str, Any]:
    """Get historical OHLC candles for one EPIC: at most 1000 per call. By default returns the
    latest 50 MINUTE_15 candles in a compact columnar form (time and mid-price open, high, low,
    close, volume); format="full" returns the broker's bid/ask candles. Resolutions: MINUTE,
    MINUTE_5, MINUTE_15, MINUTE_30, HOUR, HOUR_4, DAY, WEEK. Use from_date/to_date (UTC,
    YYYY-MM-DDTHH:MM:SS) for a fixed window, cap_stream_candles for live bars and
    cap_market_get for the current price. Read-only."""
    if format not in _PRICE_FORMATS:
        raise ToolError(f"INVALID_REQUEST: format must be 'compact' or 'full' (got {format!r}).")
    if not 1 <= max <= _MAX_CANDLES:
        raise ToolError(f"INVALID_REQUEST: max must be between 1 and {_MAX_CANDLES}.")
    dates: dict[str, str | None] = {"from_date": from_date, "to_date": to_date}
    for name, value in dates.items():
        if value is None:
            continue
        if (match := _BROKER_DATE.fullmatch(value)) is None:
            raise ToolError(f"INVALID_REQUEST: {name} must look like 2026-11-29T10:00:00 (UTC).")
        dates[name] = match.group(1)
    from_date, to_date = dates["from_date"], dates["to_date"]
    app = get_app()
    await app.session.ensure_logged_in()
    raw = await app.markets.prices(
        epic, resolution=resolution, max_candles=max, from_date=from_date, to_date=to_date
    )
    if format == "full":
        return raw
    return compact_candles(raw, epic=epic, resolution=resolution)


@mcp.tool(title="Get client sentiment", annotations=_READ_ONLY)
async def cap_market_sentiment(
    market_id: Annotated[
        str,
        Field(description="Market id to look up; on Capital.com this is normally the EPIC (e.g. GOLD) from cap_market_search."),
    ],
) -> dict[str, Any]:
    """Get client sentiment for one market: the percentage of Capital.com clients holding long
    versus short positions in it. Use it as a positioning gauge next to cap_market_prices.
    Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.markets.sentiment([market_id])


# ============================================================
# Account tools
# ============================================================


@mcp.tool(title="List accounts", annotations=_READ_ONLY)
async def cap_account_list() -> dict[str, Any]:
    """List every account on this login with its balance figures, currency and type, plus
    active_account_id. Use it to check funds before a trade or to find an id for
    cap_session_switch_account. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    data = await app.accounts.list()
    data["active_account_id"] = app.session.get_status().account_id
    return data


@mcp.tool(title="Get account preferences", annotations=_READ_ONLY)
async def cap_account_preferences_get() -> dict[str, Any]:
    """Show the active account's trading preferences: whether hedging mode is on and the
    leverage set for each asset class. Read them before changing anything with
    cap_account_preferences_set. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.accounts.get_preferences()


@mcp.tool(title="Update account preferences", annotations=_DESTRUCTIVE_IDEMPOTENT)
async def cap_account_preferences_set(
    hedging_mode: Annotated[
        bool | None,
        Field(description="true turns hedging mode on, false turns it off; omit to leave it unchanged."),
    ] = None,
    leverages: Annotated[
        dict[str, int] | None,
        Field(
            description=(
                "Leverage per asset class, e.g. {\"SHARES\": 5}; classes: SHARES, CURRENCIES, "
                "INDICES, CRYPTOCURRENCIES, COMMODITIES. Omit to leave leverage unchanged."
            )
        ),
    ] = None,
    confirm: Confirm = False,
) -> dict[str, Any]:
    """Change the active account's preferences: hedging mode and/or leverage per asset class.
    This changes the real account's settings and affects margin on later trades. Needs
    confirm=true; it does not need trading to be enabled, but dry-run mode blocks it. Pass only
    what you want to change, and read the current values first with
    cap_account_preferences_get. With nothing to change it is refused with INVALID_REQUEST."""
    leverages = leverages or None  # an empty mapping changes nothing
    require_changes(
        {"hedging_mode": hedging_mode, "leverages": leverages},
        tool="cap_account_preferences_set",
    )
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.accounts.set_preferences(
        hedging=hedging_mode, leverages=leverages, confirm=confirm
    )


def _require_last_period(last_period: int, from_date: str | None, to_date: str | None) -> None:
    """Refuse a look-back below one second when it is used (no dates); the SDK caps the top."""
    if from_date is None and to_date is None and last_period < 1:
        raise ToolError("INVALID_REQUEST: last_period must be between 1 and 86400 seconds.")


_BROKER_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"
_TRANSACTIONS_CAP = 100  # rows the broker returns for one transactions request


def _clamp_to_now(to_date: str | None) -> str | None:
    """`to_date` unless it is later than now (UTC); then now, in the form the SDK sends.

    The broker answers a future end date with an error or nothing useful. A value the SDK
    cannot read is passed on unchanged, so its own refusal names it.
    """
    if to_date is None:
        return None
    text = to_date.strip()
    if text[-1:] in ("Z", "z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return to_date
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    return now.strftime(_BROKER_DATE_FORMAT) if parsed > now else to_date


def _oldest(rows: list[Any]) -> str | None:
    """The oldest date of the rows as the broker gives it: dateUtc, or date if no row has one.

    The two fields are never mixed (they can differ by the time zone).
    """
    for key in ("dateUtc", "date"):
        dates = [r[key] for r in rows if isinstance(r, dict) and isinstance(r.get(key), str)]
        if dates:
            return min(dates)
    return None


def _with_truncation(result: dict[str, Any]) -> dict[str, Any]:
    """Add `truncated` and `oldest_returned` to a transactions result.

    The broker cuts a request at 100 rows without saying so, so a full page is taken as cut
    (a window with exactly 100 rows is reported the same way).
    """
    if not isinstance(result, dict):
        return result
    rows = result.get("transactions")
    if not isinstance(rows, list):
        return {**result, "truncated": False, "oldest_returned": None}
    truncated = len(rows) >= _TRANSACTIONS_CAP
    return {**result, "truncated": truncated, "oldest_returned": _oldest(rows) if truncated else None}


@mcp.tool(title="Get account activity history", annotations=_READ_ONLY)
async def cap_account_history_activity(
    from_date: HistoryFrom = None,
    to_date: HistoryTo = None,
    last_period: LastPeriod = 600,
    detailed: Annotated[
        bool, Field(description="true asks the broker for the full details of each activity.")
    ] = False,
    deal_id: Annotated[
        str | None, Field(description="Only return activity for this deal id.")
    ] = None,
) -> dict[str, Any]:
    """Get the account's activity log: positions opened and closed, orders placed, amended or
    cancelled. Covers the last 600 seconds by default; use last_period or from_date/to_date for
    other periods: up to 31 days per call, fetched a day at a time, newest first (no to_date =
    now, no from_date = one day before to_date). detailed=true gives full details, deal_id one
    deal. For money movements (deposits, withdrawals, P&L, fees) use
    cap_account_history_transactions. Read-only."""
    _require_last_period(last_period, from_date, to_date)
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.accounts.history_activity(
        last_period=last_period,
        from_date=from_date,
        to_date=_clamp_to_now(to_date),
        detailed=detailed,
        deal_id=deal_id,
    )


@mcp.tool(title="Get transaction history", annotations=_READ_ONLY)
async def cap_account_history_transactions(
    from_date: HistoryFrom = None,
    to_date: HistoryTo = None,
    last_period: LastPeriod = 600,
    type: Annotated[
        str | None,
        Field(
            description=(
                "Transaction type to filter by, passed to the broker as given "
                "(e.g. DEPOSIT, WITHDRAWAL, TRADE, SWAP); omit for all types."
            )
        ),
    ] = None,
) -> dict[str, Any]:
    """Get the account's money movements: deposits, withdrawals, realised trade P&L, overnight
    fees and other cash transactions. Covers the last 600 seconds by default; widen it with
    last_period or from_date/to_date and filter with type. At most 100 rows come back, newest
    first; truncated=true (with oldest_returned) means older rows may have been cut (the broker
    returns at most 100 rows per query): narrow the dates.
    For a log of positions and orders use cap_account_history_activity. Read-only."""
    _require_last_period(last_period, from_date, to_date)
    app = get_app()
    await app.session.ensure_logged_in()
    result = await app.accounts.history_transactions(
        last_period=last_period, type_=type, from_date=from_date, to_date=_clamp_to_now(to_date)
    )
    return _with_truncation(result)


@mcp.tool(title="Top up demo account", annotations=_STATE_CHANGE)
async def cap_account_demo_topup(
    amount: Annotated[
        float, Field(description="Amount of virtual money to add, in the demo account's currency.")
    ],
    confirm: Confirm = False,
) -> dict[str, Any]:
    """Add virtual funds to the active demo account's balance. Works only when the server runs
    against the demo environment (CAP_ENV=demo) and is refused on live. Needs confirm=true; it
    does not need trading to be enabled. Check the new balance with cap_account_list."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.accounts.demo_topup(amount, confirm=confirm)


# ============================================================
# Trading tools — read-only + confirmations
# ============================================================


@mcp.tool(title="List open positions", annotations=_READ_ONLY)
async def cap_trade_positions_list() -> dict[str, Any]:
    """List all open positions on the active account, each with its deal id, market, direction,
    size, open level, unrealised P&L and any stop or limit. Use it to check exposure, to find
    the deal_id for cap_trade_positions_get, cap_trade_positions_amend and
    cap_trade_positions_close, and to reconcile after a TIMEOUT. Pending orders are listed by
    cap_trade_orders_list. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.trading.list_positions()


@mcp.tool(title="Get position", annotations=_READ_ONLY)
async def cap_trade_positions_get(
    deal_id: Annotated[
        str,
        Field(
            description=(
                "The position id: from cap_trade_positions_list or the position_deal_id of an "
                "execute result; not the confirmation's dealId (that is the order id)."
            )
        ),
    ],
) -> dict[str, Any]:
    """Get one open position by deal id, with its direction, size, open level, stop and limit
    and the market's current prices. Use it to check a position after executing or amending
    it; cap_trade_positions_list shows all of them at once. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.trading.get_position(deal_id)


@mcp.tool(title="List working orders", annotations=_READ_ONLY)
async def cap_trade_orders_list() -> dict[str, Any]:
    """List the active account's working orders (pending LIMIT/STOP orders that have not
    triggered yet), each with its deal id, market, direction, size and level. Use it to find the
    deal_id for cap_trade_orders_amend and cap_trade_orders_cancel, and to reconcile after a
    TIMEOUT. Open positions are listed by cap_trade_positions_list. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.trading.list_orders()


@mcp.tool(title="Get deal confirmation", annotations=_READ_ONLY)
async def cap_trade_confirm_get(
    deal_reference: Annotated[
        str,
        Field(description="dealReference returned by an execute, close, cancel or amend call (e.g. o_...)."),
    ],
) -> dict[str, Any]:
    """Read the broker's deal confirmation for a deal reference once and return it as the
    broker sent it: dealStatus (ACCEPTED or REJECTED) and the resulting dealId. Use it to check
    a deal sent with wait_for_confirm=false or one that came back TIMEOUT; to keep polling until
    the broker decides, use cap_trade_confirm_wait. Read-only."""
    await get_app().session.ensure_logged_in()
    return await get_confirmation(deal_reference)


@mcp.tool(title="Wait for deal confirmation", annotations=_READ_ONLY)
async def cap_trade_confirm_wait(
    deal_reference: Annotated[
        str,
        Field(description="dealReference returned by an execute, close, cancel or amend call (e.g. o_...)."),
    ],
    timeout_s: Annotated[
        float, Field(description="Seconds to keep polling before returning TIMEOUT (default 15).")
    ] = 15.0,
    poll_interval_ms: Annotated[
        int, Field(description="Milliseconds between polls (default 500).")
    ] = 500,
) -> dict[str, Any]:
    """Poll the broker's deal confirmation for a deal reference until it is ACCEPTED or REJECTED
    or timeout_s passes. Returns the confirmation with status set to its dealStatus, or
    {"status": "TIMEOUT"}. TIMEOUT is ambiguous: the deal may still have gone through, so check
    cap_trade_positions_list or cap_trade_orders_list before retrying anything. For one read
    use cap_trade_confirm_get. Read-only."""
    await get_app().session.ensure_logged_in()
    return await wait_for_confirmation(
        deal_reference, timeout_s=timeout_s, poll_interval_ms=poll_interval_ms
    )


# ============================================================
# Trading tools — preview (no side effects)
# ============================================================


def _marked(result: dict[str, Any], *, placed: bool = False) -> dict[str, Any]:
    """Add the account marker (environment + current account id, read at call time).

    With ``placed`` the broker action is already done: a failure reading the session status
    falls back to the result's own ``active_account_id`` (else None) instead of an error.
    """
    app = get_app()
    environment = app.config.cap_env.value
    if placed:
        try:
            account_id = app.session.get_status().account_id
        except Exception:  # noqa: BLE001 - never turn a completed broker action into an error
            logger.warning("Could not read the session status for the account marker", exc_info=True)
            account_id = result.get("active_account_id")
    else:
        account_id = app.session.get_status().account_id
    if placed and "account" in result:
        # The order is already placed at this point: never turn that into a tool
        # error over a key collision; keep the SDK result and add the marker aside.
        marker = with_account({}, environment=environment, account_id=account_id)["account"]
        return {**result, "account_marker": marker}
    return with_account(result, environment=environment, account_id=account_id)


def _preview_result(preview: Any, extra_checks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The preview as tool output: failed checks carry the setting hint, then the account marker.

    `extra_checks` are added to the returned checks only (the stored preview is untouched); one
    that failed makes all_checks_passed false.
    """
    result = preview_to_dict(preview, get_app().config.cap_preview_cache_ttl_s)
    checks = [*result["checks"], *(extra_checks or [])]
    result["checks"] = [
        {**c, "message": plain_decimals(str(c.get("message", "")))}
        if c.get("passed", True)
        else {
            **c,
            "message": plain_decimals(
                _hinted(
                    str(c.get("message", "")),
                    scan=_check_scan(c.get("check"), c.get("message", "")),
                )
            ),
        }
        for c in checks
    ]
    if any(not c.get("passed", True) for c in extra_checks or []):
        result["all_checks_passed"] = False
    return _marked(result)


async def _open_positions_check(app: Any) -> dict[str, Any]:
    """The `max_open_positions` check for a position preview, in the SDK's check shape.

    Mirrors the SDK's execute guard: it counts the positions on the active account and refuses
    when the count has reached CAP_MAX_OPEN_POSITIONS. (Working orders are not counted and are
    not checked.) One read of the positions list; if it fails the check says it was not
    evaluated and passes, so the preview is neither failed nor blocked by it.
    """
    limit = app.risk_policy.max_open_positions
    try:
        listing = await app.trading.list_positions()
        positions = listing.get("positions") if isinstance(listing, dict) else None
        count = len(positions) if isinstance(positions, list) else None
    except Exception:  # noqa: BLE001 - any read failure leaves the check unevaluated
        logger.debug("max_open_positions: could not read the positions", exc_info=True)
        count = None
    if count is None:
        return {
            "check": "max_open_positions",
            "passed": True,
            "message": (
                f"Open positions were not checked (the positions could not be read); "
                f"the limit of {limit} is checked again when the preview is executed."
            ),
        }
    if count >= limit:
        return {
            "check": "max_open_positions",
            "passed": False,
            "message": (
                f"Open position limit reached ({count}/{limit}). "
                "Close a position or raise CAP_MAX_OPEN_POSITIONS."
            ),
        }
    return {
        "check": "max_open_positions",
        "passed": True,
        "message": f"Open positions: {count} of {limit} allowed.",
    }


@mcp.tool(title="Preview position", annotations=_READ_ONLY)
async def cap_trade_preview_position(
    epic: Epic,
    direction: Direction_,
    size: Size,
    guaranteed_stop: GuaranteedStop = False,
    trailing_stop: TrailingStop = False,
    stop_level: StopLevel = None,
    stop_distance: StopDistance = None,
    stop_amount: StopAmount = None,
    profit_level: ProfitLevel = None,
    profit_distance: ProfitDistance = None,
    profit_amount: ProfitAmount = None,
) -> dict[str, Any]:
    """Check a market order (buy or sell now) without sending it: trading enabled, EPIC allowed,
    daily order limit, market open (fails when the market is closed), size against the broker's
    rules, the size limit and the open-position limit. A stop or take-profit level
    cannot be combined with a distance or amount for the same side. If all_checks_passed is true, pass preview_id to
    cap_trade_execute_position; by default a preview executes once, expires after about 2
    minutes and is tied to the account it was made on. For a pending order use
    cap_trade_preview_working_order. The result names the account."""
    require_positive_size(size)
    app = get_app()
    await app.session.ensure_logged_in()
    request = PreviewPositionRequest(
        epic=epic,
        direction=Direction(direction),
        size=size,
        guaranteed_stop=guaranteed_stop,
        trailing_stop=trailing_stop,
        stop_level=stop_level,
        stop_distance=stop_distance,
        stop_amount=stop_amount,
        profit_level=profit_level,
        profit_distance=profit_distance,
        profit_amount=profit_amount,
    )
    preview = await app.trading.preview_position(request)
    # An already failed preview stays failed; skip the extra read then.
    extra = [await _open_positions_check(app)] if preview.all_checks_passed else None
    return _preview_result(preview, extra)


@mcp.tool(title="Preview working order", annotations=_READ_ONLY)
async def cap_trade_preview_working_order(
    epic: Epic,
    direction: Direction_,
    type: OrderType_,
    level: Annotated[float, Field(description="Price level at which the order triggers.")],
    size: Size,
    guaranteed_stop: GuaranteedStop = False,
    trailing_stop: TrailingStop = False,
    stop_level: StopLevel = None,
    stop_distance: StopDistance = None,
    stop_amount: StopAmount = None,
    profit_level: ProfitLevel = None,
    profit_distance: ProfitDistance = None,
    profit_amount: ProfitAmount = None,
    good_till_date: GoodTillDate = None,
) -> dict[str, Any]:
    """Check a working order (a pending LIMIT or STOP order that triggers at level) without
    sending it. Same checks as cap_trade_preview_position with the working-order size limit, but
    a closed market does not fail it. A stop or take-profit level cannot be combined with a
    distance or amount for the same side. Nothing is sent to the broker. If all_checks_passed is
    true, pass preview_id to cap_trade_execute_working_order; by default a preview executes once,
    expires after about 2 minutes and is tied to the account it was made on. The result names
    the account (demo/live)."""
    require_positive_size(size)
    app = get_app()
    await app.session.ensure_logged_in()
    request = PreviewWorkingOrderRequest(
        epic=epic,
        direction=Direction(direction),
        type=WorkingOrderType(type),
        level=level,
        size=size,
        guaranteed_stop=guaranteed_stop,
        trailing_stop=trailing_stop,
        stop_level=stop_level,
        stop_distance=stop_distance,
        stop_amount=stop_amount,
        profit_level=profit_level,
        profit_distance=profit_distance,
        profit_amount=profit_amount,
        good_till_date=good_till_date,
    )
    preview = await app.trading.preview_working_order(request)
    return _preview_result(preview)


# ============================================================
# Trading tools — execute / close / cancel (side effects, guarded by the SDK)
# ============================================================


def _risk_engine() -> Any:
    """The SDK risk engine whose guards the execute and amend calls run (patched in tests)."""
    from capital_cli.core.risk import get_risk_engine

    return get_risk_engine()


def _sdk_guards_pass(config: Any, confirm: bool) -> bool:
    """True when the SDK's first mutation guards pass: trading on, no dry-run, confirmation.

    While one of them fails, the SDK refuses with its own error (TRADING_DISABLED,
    DRY_RUN_ENABLED, CONFIRM_REQUIRED) before anything else, so the server's own checks
    never run ahead of those.
    """
    if not config.cap_allow_trading or config.cap_dry_run:
        return False
    return bool(confirm) or not config.cap_require_explicit_confirm


_UNCHECKABLE_PREVIEW = (
    "This preview cannot be re-checked against the current limits. Create a new preview."
)


def _recheck_preview_limits(app: Any, preview_id: str, *, confirm: bool, working_order: bool) -> None:
    """Refuse a stored preview that the CURRENT allowlist, daily limit or size limit forbids.

    The SDK's execute guard re-checks only trading, dry-run, confirm, the stored checks, the
    account and the open-position limit, so a preview made earlier (or before a restart with
    tighter settings) could pass the daily, allowlist or size limit. This runs right before
    the SDK's execute and only reads: the preview stays unclaimed and nothing is written.

    Wherever the SDK would refuse first (guards not passed, preview missing or expired, failed
    checks, another account, the wrong kind, already executed) this returns without a
    refusal of its own, so the caller gets the SDK's error exactly as before.
    """
    engine = _risk_engine()
    config = engine.config
    if not _sdk_guards_pass(config, confirm):
        return
    preview = engine.state.load_preview(preview_id)
    if preview is None:
        # Not in the state file. The SDK's accessor answers from this process's cache, or
        # raises PREVIEW_NOT_FOUND / PREVIEW_EXPIRED: the SDK guard's own next error. With no
        # stored record it writes nothing to the state file.
        preview = engine.get_preview(preview_id)
    elif preview.is_expired(config.cap_preview_cache_ttl_s):
        return  # the SDK raises PREVIEW_EXPIRED itself
    if not preview.all_checks_passed:
        return  # PREVIEW_CHECKS_FAILED
    active = app.session.account_id
    if preview.account_id and active and preview.account_id != active:
        return  # PREVIEW_ACCOUNT_MISMATCH
    request = preview.normalized_request
    if not isinstance(request, dict):
        raise CapitalCLIError(ErrorCode.RISK_LIMIT, _UNCHECKABLE_PREVIEW)
    if ("type" in request) != working_order:
        return  # the SDK refuses the wrong kind (INVALID_REQUEST)
    if config.preview_single_use and preview.executed_at is not None:
        return  # PREVIEW_ALREADY_USED (after the SDK's open-position check, as before)
    epic, size = request.get("epic"), request.get("size")
    if (
        not isinstance(epic, str)
        or not epic.strip()
        or isinstance(size, bool)
        or not isinstance(size, int | float)
        or not math.isfinite(size)
        or size <= 0
    ):
        raise CapitalCLIError(ErrorCode.RISK_LIMIT, _UNCHECKABLE_PREVIEW)
    if not config.is_epic_allowed(epic):
        raise CapitalCLIError(
            ErrorCode.EPIC_NOT_ALLOWED,
            f"{epic} is not in the allowed markets (CAP_ALLOWED_EPICS). "
            "Create a new preview after changing the setting.",
        )
    count = engine.state.get_order_count(datetime.now(UTC).date().isoformat())
    if not isinstance(count, int) or isinstance(count, bool):
        raise CapitalCLIError(ErrorCode.RISK_LIMIT, _UNCHECKABLE_PREVIEW)
    daily = config.cap_max_orders_per_day
    if count >= daily:
        raise CapitalCLIError(
            ErrorCode.RISK_LIMIT,
            f"Daily order limit reached ({count}/{daily} today, resets at 00:00 UTC). "
            "The limit is set by CAP_MAX_ORDERS_PER_DAY.",
        )
    if working_order:
        limit, setting = config.cap_max_working_order_size, "CAP_MAX_WORKING_ORDER_SIZE"
    else:
        limit, setting = config.cap_max_position_size, "CAP_MAX_POSITION_SIZE"
    if size > limit:
        raise CapitalCLIError(
            ErrorCode.RISK_LIMIT, f"Size {size} exceeds the limit of {limit} set by {setting}."
        )


_EXECUTE_LOCK: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None


def _stored_preview(preview_id: str) -> Any:
    """The stored preview record, read without side effects (get_preview deletes an expired
    one); None when it is missing or the store cannot be read."""
    try:
        return _risk_engine().state.load_preview(preview_id)
    except Exception:  # noqa: BLE001 - an unreadable store: unknown
        return None


async def _execute_marked(call: Any, preview_id: str) -> Any:
    """Run an SDK execute; an error that may have come after the order was sent says so.

    Right before the order POST the SDK counts the order (and, in block mode, claims the
    preview); it undoes both only when the broker certainly did not take the order, and it
    stores the deal reference once the POST is answered. An order whose answer or confirmation
    could not be read is a result (confirmation TIMEOUT), not an error. A POST without a clear
    answer (timeout, dropped connection, HTTP 3xx or 5xx) raises UPSTREAM_ERROR ending with the SDK's
    "may have processed" sentence: the message then says, once and in this server's words, that
    the order may have been sent. See `_was_sent` for the full rule. PREVIEW_ALREADY_USED
    never gets a sentence.

    The SDK's order day and its count are read before and after the call: with
    CAP_PREVIEW_REUSE=allow (no claim is recorded) a count that rose on the same day is the
    evidence that the order was counted and the count not undone, so the SDK did not judge the
    failure a certain refusal; a day that changed meanwhile (00:00 UTC) counts as that evidence
    too, since the count of another day says nothing.

    An exception that is not an SDK error becomes INTERNAL_ERROR with the sentence, unless the
    order was certainly not sent; then it propagates unchanged. Cancellation is never caught.
    """
    before = _stored_preview(preview_id)
    count_before = _order_count()
    try:
        return await call()
    except CapitalCLIError as exc:
        if sent := _was_sent(exc, preview_id, before, counted=_counted(count_before)):
            setattr(exc, _SENT_MARK, sent)
        raise
    except Exception as exc:
        if not (sent := _was_sent(exc, preview_id, before, counted=_counted(count_before))):
            raise
        error = CapitalCLIError(ErrorCode.INTERNAL_ERROR, str(exc) or type(exc).__name__)
        setattr(error, _SENT_MARK, sent)
        raise error from exc


def _order_count() -> tuple[str, int] | None:
    """The SDK's order day now and its order count; None when the count cannot be read."""
    from capital_cli.core.risk import order_day

    day = order_day()
    try:
        count = _risk_engine().state.get_order_count(day)
    except Exception:  # noqa: BLE001 - an unreadable count gives no evidence
        return None
    return (day, count) if isinstance(count, int) and not isinstance(count, bool) else None


def _counted(before: tuple[str, int] | None) -> bool:
    """True when the order may have been counted since `before` (day and count, read before the
    call): the count is readable now and higher on the same day, or the order day has changed
    since (around 00:00 UTC the count is no evidence that nothing was sent). An unreadable count
    before or after gives no evidence: False."""
    if before is None:
        return False
    after = _order_count()
    if after is None:
        return False
    if after[0] != before[0]:
        return True
    return after[1] > before[1]


async def _trading_request(call: Any) -> Any:
    """Run a close/cancel/amend; an SDK error is marked as a trading request (see
    `_sdk_error_message`: its "may have processed" sentence names the trading list tools)."""
    try:
        return await call()
    except CapitalCLIError as exc:
        setattr(exc, _TRADING_MARK, True)
        raise


# Refusals the SDK raises before the order POST (never after it), from the frozen code list.
_PRE_SEND_CODES = frozenset(
    code
    for code in all_error_codes()
    if code.startswith("PREVIEW_")
    or code
    in {
        ErrorCode.TRADING_DISABLED, ErrorCode.DRY_RUN_ENABLED, ErrorCode.CONFIRM_REQUIRED,
        ErrorCode.RISK_LIMIT, ErrorCode.EPIC_NOT_ALLOWED, ErrorCode.INVALID_REQUEST,
        ErrorCode.CONFIG_INVALID,
    }
)  # fmt: skip


def _preview_reuse_allowed() -> bool:
    """True when CAP_PREVIEW_REUSE=allow (no claim is recorded); False when unreadable."""
    try:
        return not getattr(_risk_engine().config, "preview_single_use", True)
    except Exception:  # noqa: BLE001 - unreadable: judge by the stored preview
        return False


def _was_sent(
    exc: Exception, preview_id: str, before: Any, *, counted: bool = False
) -> bool | str:
    """True: the broker accepted the order; "maybe": it may have; False: not sent / unknown.

    In order: PREVIEW_ALREADY_USED is never "sent"; an SDK error carrying the SDK's "may have
    processed" sentence is "maybe"; a refusal the broker certainly did not take (the SDK's
    `order_definitely_not_accepted`, or a pre-send code) is not sent; with
    CAP_PREVIEW_REUSE=allow (no claim recorded) a non-SDK exception is "maybe", an SDK error
    after which the order count had risen on the same day, or the order day had changed
    (`counted`, see `_counted`), is "maybe", and any other SDK error not sent (the SDK counts the order right
    before the POST, so an error without a raised count came before it); in block mode the
    stored preview tells.
    """
    from capital_cli.core.errors import SessionError, UpstreamError
    from capital_cli.core.risk import order_definitely_not_accepted

    code = _error_code(exc)
    if code == ErrorCode.PREVIEW_ALREADY_USED:
        return False
    sdk = isinstance(exc, CapitalCLIError)
    if isinstance(exc, CapitalCLIError) and _strip_sdk_may_be_processed(exc.message)[1]:
        return "maybe"
    if order_definitely_not_accepted(exc) or code in _PRE_SEND_CODES:
        return False
    if _preview_reuse_allowed():
        # No claim tells: before the stored-preview rules, since a preview claimed under block
        # is sent again under allow (after a restart with the other setting).
        return "maybe" if not sdk or counted else False
    transport = "maybe" if not sdk or isinstance(exc, UpstreamError | SessionError) else False
    if before is None:
        return transport
    if before.executed_at is not None:
        return False  # consumed before the call: the SDK refused before sending
    after = _stored_preview(preview_id)
    if after is None:
        return transport
    if after.executed_at is None:
        return False
    return True if after.deal_reference else "maybe"


def _execute_lock() -> asyncio.Lock:
    """The one lock that serialises executes in this process, made for the running loop.

    The SDK counts an order (and claims its preview) right before the order POST, after its own
    reads, so two executes re-checked side by side by this server would both see room under the
    daily limit. Holding this lock across the server's re-check and the SDK execute (through
    the confirmation wait) keeps the re-check and the SDK's count together and makes executes
    run one at a time. Positions and working orders share it. Separate server processes are not
    coordinated.
    """
    global _EXECUTE_LOCK
    loop = asyncio.get_running_loop()
    if _EXECUTE_LOCK is None or _EXECUTE_LOCK[0] is not loop:
        _EXECUTE_LOCK = (loop, asyncio.Lock())
    return _EXECUTE_LOCK[1]


@mcp.tool(title="Execute previewed position", annotations=_DESTRUCTIVE)
async def cap_trade_execute_position(
    preview_id: Annotated[
        str, Field(description="preview_id of a passing cap_trade_preview_position result.")
    ],
    confirm: Confirm = False,
    wait_for_confirm: WaitForConfirm = True,
    timeout_s: ConfirmTimeout = 15.0,
) -> dict[str, Any]:
    """Step 2: place a real market order from a passing cap_trade_preview_position preview.
    Needs confirm=true, trading on, open-position room. Daily and size limits and allowlist
    are checked again (EPIC_NOT_ALLOWED / RISK_LIMIT). A preview runs once by default.
    PREVIEW_CHECKS_FAILED: failed checks; PREVIEW_ACCOUNT_MISMATCH: another account.
    TIMEOUT is ambiguous (was sent; confirmation.error says why): check
    cap_trade_positions_list. An error saying it may have been sent: do not send it again;
    check the lists. Other errors: not placed. Returns dealReference, confirmation, account,
    position_deal_id."""
    app = get_app()
    await app.session.ensure_logged_in()
    async with _execute_lock():
        _recheck_preview_limits(app, preview_id, confirm=confirm, working_order=False)
        result = await _execute_marked(
            lambda: app.trading.execute_position(
                preview_id, confirm=confirm, wait=wait_for_confirm, timeout_s=timeout_s
            ),
            preview_id,
        )
    if (deal_id := position_deal_id(result)) is not None and "position_deal_id" not in result:
        result = {**result, "position_deal_id": deal_id}
    return _marked(result, placed=True)


@mcp.tool(title="Execute previewed working order", annotations=_DESTRUCTIVE)
async def cap_trade_execute_working_order(
    preview_id: Annotated[
        str, Field(description="preview_id of a passing cap_trade_preview_working_order result.")
    ],
    confirm: Confirm = False,
    wait_for_confirm: WaitForConfirm = True,
    timeout_s: ConfirmTimeout = 15.0,
) -> dict[str, Any]:
    """Step 2: place a real working order (LIMIT/STOP) from a passing
    cap_trade_preview_working_order preview. Needs confirm=true and trading on. Daily and size
    limits and allowlist are checked again. A preview runs once by default.
    PREVIEW_CHECKS_FAILED: failed checks; PREVIEW_ACCOUNT_MISMATCH: another account.
    TIMEOUT is ambiguous (order was sent; confirmation.error says why): check
    cap_trade_orders_list. An error saying it may have been sent: do not send it again; check
    the lists. Other errors: not placed (preview usable). Returns dealReference, confirmation,
    account marker."""
    app = get_app()
    await app.session.ensure_logged_in()
    async with _execute_lock():
        _recheck_preview_limits(app, preview_id, confirm=confirm, working_order=True)
        result = await _execute_marked(
            lambda: app.trading.execute_working_order(
                preview_id, confirm=confirm, wait=wait_for_confirm, timeout_s=timeout_s
            ),
            preview_id,
        )
    return _marked(result, placed=True)


@mcp.tool(title="Close position", annotations=_DESTRUCTIVE)
async def cap_trade_positions_close(
    deal_id: PositionDealId,
    confirm: Confirm = False,
    wait_for_confirm: WaitForConfirm = True,
    timeout_s: ConfirmTimeout = 15.0,
) -> dict[str, Any]:
    """Close a whole open position at market on the configured account: a real trade. Needs
    confirm=true and trading enabled (dry-run mode blocks it); the EPIC allowlist is not
    applied, so any open position can be closed. To remove a pending order that has not
    triggered, use cap_trade_orders_cancel. A TIMEOUT confirmation means the request was sent
    (confirmation.error says why it could not be read): check cap_trade_positions_list before
    retrying. The result names the account (demo/live)."""
    app = get_app()
    await app.session.ensure_logged_in()
    result = await _trading_request(
        lambda: app.trading.close_position(
            deal_id, confirm=confirm, wait=wait_for_confirm, timeout_s=timeout_s
        )
    )
    return _marked(result, placed=True)


@mcp.tool(title="Cancel working order", annotations=_DESTRUCTIVE)
async def cap_trade_orders_cancel(
    deal_id: OrderDealId,
    confirm: Confirm = False,
    wait_for_confirm: WaitForConfirm = True,
    timeout_s: ConfirmTimeout = 15.0,
) -> dict[str, Any]:
    """Cancel a real working order that has not triggered yet, on the configured account. Needs
    confirm=true and trading enabled (dry-run mode blocks it); the EPIC allowlist is not
    applied. To exit an open position, use cap_trade_positions_close instead. A TIMEOUT
    confirmation means the request was sent (confirmation.error says why it could not be read):
    check cap_trade_orders_list before retrying. The result names the account (demo/live)."""
    app = get_app()
    await app.session.ensure_logged_in()
    result = await _trading_request(
        lambda: app.trading.cancel_order(
            deal_id, confirm=confirm, wait=wait_for_confirm, timeout_s=timeout_s
        )
    )
    return _marked(result, placed=True)


# ============================================================
# Trading tools — amend (side effects, guarded by the SDK)
# ============================================================


@mcp.tool(title="Amend position", annotations=_DESTRUCTIVE)
async def cap_trade_positions_amend(
    deal_id: PositionDealId,
    stop_level: Annotated[
        float | None, Field(description="New stop-loss price level. Alternative to stop_distance.")
    ] = None,
    stop_distance: Annotated[
        float | None,
        Field(
            description=(
                "New stop-loss distance in price units, measured from the reference price the "
                "broker uses for the position (its opening level in our checks). Alternative to "
                "stop_level."
            )
        ),
    ] = None,
    profit_level: Annotated[
        float | None, Field(description="New take-profit price level. Alternative to profit_distance.")
    ] = None,
    profit_distance: Annotated[
        float | None,
        Field(
            description=(
                "New take-profit distance in price units, measured from the reference price the "
                "broker uses for the position (its opening level in our checks). Alternative to "
                "profit_level."
            )
        ),
    ] = None,
    guaranteed_stop: Annotated[
        bool | None,
        Field(description="true switches to a guaranteed stop, false to a normal one; omit to leave unchanged."),
    ] = None,
    trailing_stop: Annotated[
        bool | None,
        Field(description="true makes the stop trailing (give stop_distance), false turns trailing off; omit to leave unchanged."),
    ] = None,
    remove_stop: PositionRemoveStop = False,
    remove_profit: RemoveProfit = False,
    confirm: Confirm = False,
    wait_for_confirm: WaitForConfirm = True,
    timeout_s: ConfirmTimeout = 15.0,
) -> dict[str, Any]:
    """Change the stop-loss and/or take-profit of a real open position. Pass at least one field
    to change (none is refused with INVALID_REQUEST). The stop and take-profit you do not
    mention are kept; remove_stop / remove_profit remove them. A trailing stop is kept on a
    best effort basis (re-sent at the current distance). No preview, allowlist or size check; confirm=true
    and enabled trading are required (dry-run mode blocks it). For a pending order use
    cap_trade_orders_amend; check with cap_trade_positions_get. amend_request is what was sent;
    the result names the account."""
    require_changes(
        {
            "stop_level": stop_level,
            "stop_distance": stop_distance,
            "profit_level": profit_level,
            "profit_distance": profit_distance,
            "guaranteed_stop": guaranteed_stop,
            "trailing_stop": trailing_stop,
            "remove_stop": remove_stop or None,
            "remove_profit": remove_profit or None,
        },
        tool="cap_trade_positions_amend",
    )
    require_exclusive_inputs(
        {"stop_level": stop_level, "stop_distance": stop_distance,
         "profit_level": profit_level, "profit_distance": profit_distance}
    )  # fmt: skip
    if remove_stop and (guaranteed_stop or trailing_stop):
        raise ToolError(
            "INVALID_REQUEST: remove_stop cannot be combined with guaranteed_stop or trailing_stop."
        )
    app = get_app()
    await app.session.ensure_logged_in()
    body: dict[str, Any] = {}
    if stop_level is not None:
        body["stopLevel"] = stop_level
    if stop_distance is not None:
        body["stopDistance"] = stop_distance
    if profit_level is not None:
        body["profitLevel"] = profit_level
    if profit_distance is not None:
        body["profitDistance"] = profit_distance
    if guaranteed_stop is not None:
        body["guaranteedStop"] = guaranteed_stop
    if trailing_stop is not None:
        body["trailingStop"] = trailing_stop
    result = await _trading_request(
        lambda: app.trading.amend_position(
            deal_id,
            body=body,
            confirm=confirm,
            wait=wait_for_confirm,
            timeout_s=timeout_s,
            remove_stop=remove_stop,
            remove_profit=remove_profit,
        )
    )
    return _marked(result, placed=True)


_ORDER_SIDES = (
    # (side named in the refusal, distance key, level key, the new-value keys, tool parameter, remove flag)
    ("stop", "stopDistance", "stopLevel", ("stopLevel", "stopDistance"), "stop_distance", "remove_stop"),
    ("take-profit", "profitDistance", "profitLevel", ("profitLevel", "profitDistance"), "profit_distance",
     "remove_profit"),
)  # fmt: skip


async def _refuse_dropped_order_distances(
    app: Any, deal_id: str, *, body: dict[str, Any], confirm: bool, remove_stop: bool, remove_profit: bool
) -> None:
    """Refuse an order amend that would silently remove a distance-based stop or take-profit.

    The SDK's merge carries only stopLevel / profitLevel over, so a side that the caller does
    not touch and that the order holds as a distance (stopDistance / profitDistance, no level)
    would be dropped. One extra read of the working orders, made only where the SDK would
    itself go on to read and send; elsewhere the SDK's own refusal comes first.
    """
    removed = {"remove_stop": remove_stop, "remove_profit": remove_profit}
    untouched = [
        side for side in _ORDER_SIDES if not removed[side[5]] and not any(k in body for k in side[3])
    ]
    if not untouched:
        return
    if any(removed[side[5]] and any(k in body for k in side[3]) for side in _ORDER_SIDES):
        return  # the SDK refuses remove + new value on one side (INVALID_REQUEST)
    if not _sdk_guards_pass(_risk_engine().config, confirm):
        return
    listing = await app.trading.list_orders()
    current = None
    for item in (listing or {}).get("workingOrders") or []:
        data = item.get("workingOrderData") if isinstance(item, dict) else None
        if isinstance(data, dict) and data.get("dealId") == deal_id:
            current = data
            break
    if current is None:
        return  # the SDK reports NOT_FOUND
    for name, distance_key, level_key, _keys, parameter, remove in untouched:
        distance = current.get(distance_key)
        if distance is None or current.get(level_key) is not None:
            continue
        shown = abs(distance) if isinstance(distance, int | float) and not isinstance(distance, bool) else distance
        raise ToolError(
            f"INVALID_REQUEST: This order's {name} is set as a distance ({shown}), which an amend "
            f"would remove. Pass {parameter} again, or {remove}=true."
        )


@mcp.tool(title="Amend working order", annotations=_DESTRUCTIVE)
async def cap_trade_orders_amend(
    deal_id: OrderDealId,
    level: Annotated[float | None, Field(description="New trigger price level.")] = None,
    stop_level: Annotated[
        float | None, Field(description="New stop-loss price level. Alternative to stop_distance.")
    ] = None,
    stop_distance: Annotated[
        float | None,
        Field(description="New stop-loss distance, in price units. Alternative to stop_level."),
    ] = None,
    profit_level: Annotated[
        float | None, Field(description="New take-profit price level. Alternative to profit_distance.")
    ] = None,
    profit_distance: Annotated[
        float | None,
        Field(description="New take-profit distance, in price units. Alternative to profit_level."),
    ] = None,
    good_till_date: Annotated[
        str | None,
        Field(description="New expiry date-time in UTC, ISO 8601, e.g. 2026-12-31T23:59:00."),
    ] = None,
    remove_stop: RemoveStop = False,
    remove_profit: RemoveProfit = False,
    confirm: Confirm = False,
    wait_for_confirm: WaitForConfirm = True,
    timeout_s: ConfirmTimeout = 15.0,
) -> dict[str, Any]:
    """Change a real working order that has not triggered yet: trigger level, expiry, stop-loss or
    take-profit. Give at least one field. Fields you do not mention are kept (a trailing stop
    becomes fixed); remove_stop / remove_profit remove a side. A side held as a distance must
    be restated (stop_distance / profit_distance) or removed, else INVALID_REQUEST and nothing
    is sent. No preview, allowlist or size check; needs confirm=true and trading on (dry-run
    blocks it). For an open position use cap_trade_positions_amend; check with
    cap_trade_orders_list. amend_request is what was sent."""
    require_changes(
        {
            "level": level,
            "stop_level": stop_level,
            "stop_distance": stop_distance,
            "profit_level": profit_level,
            "profit_distance": profit_distance,
            "good_till_date": good_till_date,
            "remove_stop": remove_stop or None,
            "remove_profit": remove_profit or None,
        },
        tool="cap_trade_orders_amend",
    )
    require_exclusive_inputs(
        {"stop_level": stop_level, "stop_distance": stop_distance,
         "profit_level": profit_level, "profit_distance": profit_distance}
    )  # fmt: skip
    app = get_app()
    await app.session.ensure_logged_in()
    body: dict[str, Any] = {}
    if level is not None:
        body["level"] = level
    if stop_level is not None:
        body["stopLevel"] = stop_level
    if stop_distance is not None:
        body["stopDistance"] = stop_distance
    if profit_level is not None:
        body["profitLevel"] = profit_level
    if profit_distance is not None:
        body["profitDistance"] = profit_distance
    if good_till_date is not None:
        body["goodTillDate"] = good_till_date
    await _refuse_dropped_order_distances(
        app, deal_id, body=body, confirm=confirm, remove_stop=remove_stop, remove_profit=remove_profit
    )
    result = await _trading_request(
        lambda: app.trading.amend_order(
            deal_id,
            body=body,
            confirm=confirm,
            wait=wait_for_confirm,
            timeout_s=timeout_s,
            remove_stop=remove_stop,
            remove_profit=remove_profit,
        )
    )
    return _marked(result, placed=True)


# ============================================================
# Watchlist tools
# ============================================================


@mcp.tool(title="List watchlists", annotations=_READ_ONLY)
async def cap_watchlists_list() -> dict[str, Any]:
    """List the watchlists saved on the account, with their ids and names. Use
    cap_watchlists_get to see the markets in one of them. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.watchlists.list()


@mcp.tool(title="Get watchlist", annotations=_READ_ONLY)
async def cap_watchlists_get(watchlist_id: WatchlistId) -> dict[str, Any]:
    """Get one watchlist with the markets it contains (with their EPICs). Take watchlist_id
    from cap_watchlists_list. Read-only."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.watchlists.get(watchlist_id)


@mcp.tool(title="Create watchlist", annotations=_STATE_CHANGE)
async def cap_watchlists_create(
    name: Annotated[str, Field(description="Name of the new watchlist.")],
    confirm: Confirm = False,
) -> dict[str, Any]:
    """Create a new, empty watchlist on the account. Needs confirm=true; it does not need
    trading to be enabled, but dry-run mode blocks it. Add markets afterwards with
    cap_watchlists_add_market (the new id is in the response or in cap_watchlists_list)."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.watchlists.create(name, confirm=confirm)


@mcp.tool(title="Add market to watchlist", annotations=_STATE_CHANGE)
async def cap_watchlists_add_market(
    watchlist_id: WatchlistId, epic: Epic, confirm: Confirm = False
) -> dict[str, Any]:
    """Add one market (EPIC) to an existing watchlist. Needs confirm=true; it does not need
    trading to be enabled, but dry-run mode blocks it. Undo with cap_watchlists_remove_market."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.watchlists.add_market(watchlist_id, epic, confirm=confirm)


@mcp.tool(title="Remove market from watchlist", annotations=_DESTRUCTIVE)
async def cap_watchlists_remove_market(
    watchlist_id: WatchlistId, epic: Epic, confirm: Confirm = False
) -> dict[str, Any]:
    """Remove one market (EPIC) from a watchlist; the watchlist itself stays. Needs
    confirm=true; it does not need trading to be enabled, but dry-run mode blocks it. To delete
    the whole watchlist use cap_watchlists_delete."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.watchlists.remove_market(watchlist_id, epic, confirm=confirm)


@mcp.tool(title="Delete watchlist", annotations=_DESTRUCTIVE)
async def cap_watchlists_delete(watchlist_id: WatchlistId, confirm: Confirm = False) -> dict[str, Any]:
    """Delete a whole watchlist from the account; positions and orders are not affected. Needs
    confirm=true; it does not need trading to be enabled, but dry-run mode blocks it. To remove
    a single market use cap_watchlists_remove_market."""
    app = get_app()
    await app.session.ensure_logged_in()
    return await app.watchlists.delete(watchlist_id, confirm=confirm)


# ============================================================
# Streaming tools (WebSocket; engine via app.stream)
# ============================================================


def _stream_error(error: str, message: str) -> dict[str, Any]:
    """A refused stream call, returned as data with the INVALID_REQUEST code."""
    return {"error": error, "code": "INVALID_REQUEST", "message": message}


@mcp.tool(title="Stream live prices", annotations=_READ_ONLY)
async def cap_stream_prices(
    epics: Epics,
    duration_s: StreamDuration = DEFAULT_STREAM_DURATION_S,
    update_interval_s: Annotated[
        float,
        Field(description="Minimum seconds between kept ticks of the same EPIC (default 1); ticks arriving sooner are dropped."),
    ] = 1.0,
) -> dict[str, Any]:
    """Stream live bid/offer ticks for up to 40 EPICs over a WebSocket and return them when the
    stream ends. Holds the call open for duration_s seconds (default 30, max 600; make several
    calls for longer), keeps at most one tick per EPIC per update_interval_s and returns the last 100.
    Needs CAP_WS_ENABLED=true (in the Claude Desktop extension: Live streaming); your
    client's tool timeout must exceed duration_s. For one current price use cap_market_get.
    Read-only; errors are returned as data. Up to 3 reconnects after a drop (on a new session
    if the session ended); updates during the gap are lost."""
    if (bad := invalid_duration(duration_s)) is not None:
        return bad
    if not epics:
        return _stream_error("No EPICs provided", "Specify at least one EPIC.")
    if len(epics) > 40:
        return {
            **_stream_error(
                "Too many EPICs",
                f"Max 40 concurrent subscriptions (requested: {len(epics)}).",
            ),
            "max_allowed": 40,
        }
    app = get_app()
    await app.session.ensure_logged_in()
    ticks: list[dict[str, Any]] = []
    started = datetime.now(UTC)
    last_by_epic: dict[str, datetime] = {}  # throttle each EPIC on its own clock
    try:
        async for tick in app.stream.prices(epics, duration=duration_s):
            now = datetime.now(UTC)
            if (now - last_by_epic.get(tick.epic, started)).total_seconds() >= update_interval_s:
                ticks.append(tick.model_dump())
                last_by_epic[tick.epic] = now
        return {
            "status": "completed",
            "epics_monitored": epics,
            "duration_s": duration_s,
            "ticks_received": len(ticks),
            "ticks": ticks[-100:],
        }
    except Exception as e:  # surface streaming errors as data
        return {
            "error": "Streaming failed",
            "code": _error_code(e),
            "message": _error_message(e),
            "ticks_before_error": len(ticks),
        }


@mcp.tool(title="Stream live candles", annotations=_READ_ONLY)
async def cap_stream_candles(
    epics: Epics,
    resolutions: Annotated[
        list[str],
        Field(description="Bar sizes to subscribe to, e.g. [\"MINUTE\", \"MINUTE_5\", \"HOUR\"]; at least one."),
    ],
    bar_type: Annotated[str, Field(description="classic (default) or heikin-ashi.")] = "classic",
    duration_s: StreamDuration = DEFAULT_STREAM_DURATION_S,
    update_interval_s: Annotated[
        float,
        Field(description="Minimum seconds between kept bars of the same EPIC and resolution (default 1); bars arriving sooner are dropped."),
    ] = 1.0,
) -> dict[str, Any]:
    """Stream live OHLC bars for up to 40 EPICs at one or more resolutions over a WebSocket and
    return them when the stream ends. Holds the call open for duration_s seconds (default 30,
    max 600), keeps at most one bar per EPIC and resolution per update_interval_s and returns
    the last 100. Needs CAP_WS_ENABLED=true (in the Claude Desktop extension:
    Live streaming); your client's tool timeout must exceed duration_s. For historical candles
    use cap_market_prices. Read-only; errors come back as data. Up to 3 reconnects after a
    drop (on a new session if the session ended); updates during the gap are lost."""
    if (bad := invalid_duration(duration_s)) is not None:
        return bad
    if not epics:
        return _stream_error("No EPICs provided", "Specify at least one EPIC.")
    if len(epics) > 40:
        return {
            **_stream_error(
                "Too many EPICs",
                f"Max 40 concurrent subscriptions (requested: {len(epics)}).",
            ),
            "max_allowed": 40,
        }
    if not resolutions:
        return _stream_error("No resolutions provided", "Specify at least one resolution.")
    app = get_app()
    await app.session.ensure_logged_in()
    bars: list[dict[str, Any]] = []
    started = datetime.now(UTC)
    last_by_key: dict[tuple[str, str | None], datetime] = {}  # one clock per EPIC and resolution
    try:
        async for bar in app.stream.candles(
            epics, resolutions, bar_type=bar_type, duration=duration_s
        ):
            now = datetime.now(UTC)
            key = (bar.epic, getattr(bar, "resolution", None))
            if (now - last_by_key.get(key, started)).total_seconds() >= update_interval_s:
                bars.append(bar.model_dump())
                last_by_key[key] = now
        return {
            "status": "completed",
            "epics_monitored": epics,
            "resolutions": resolutions,
            "bars_received": len(bars),
            "bars": bars[-100:],
        }
    except Exception as e:  # noqa: BLE001
        return {
            "error": "Streaming failed",
            "code": _error_code(e),
            "message": _error_message(e),
            "bars_before_error": len(bars),
        }


def _positive_number(value: Any) -> float | None:
    """`value` as a finite number above zero (a numeric string is read), else None."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


@mcp.tool(title="Stream price alerts", annotations=_READ_ONLY)
async def cap_stream_alerts(
    alerts: Annotated[
        dict[str, dict[str, Any]],
        Field(
            description=(
                "Up to 40 entries mapping an EPIC (from cap_market_search) to "
                "{\"level\": price, \"direction\": \"ABOVE\" or \"BELOW\"}, "
                "e.g. {\"GOLD\": {\"level\": 2400, \"direction\": \"ABOVE\"}}."
            )
        ),
    ],
    duration_s: StreamDuration = DEFAULT_STREAM_DURATION_S,
    auto_close: Annotated[
        bool,
        Field(
            description=(
                "true records the first hit per EPIC and stops once every alert has hit; false "
                "records every qualifying tick. It never closes a position."
            )
        ),
    ] = False,
) -> dict[str, Any]:
    """Watch up to 40 EPICs over a WebSocket and report ticks whose mid price ((bid+offer)/2) is
    at or above (ABOVE) or at or below (BELOW) each alert's level; a passed level hits at
    once. Waits up to duration_s seconds (default 30, max 600); auto_close=true ends
    once all have fired. Returns up to 100 triggered_alerts (truncated=true when more).
    Monitoring only. Needs CAP_WS_ENABLED=true (Claude Desktop extension: Live streaming); the
    tool timeout must exceed duration_s. Errors come back as data. Up to 3 reconnects after a
    drop (on a new session if the session ended); updates during the gap are lost."""
    if (bad := invalid_duration(duration_s)) is not None:
        return bad
    if not alerts:
        return _stream_error("No alerts configured", "Specify at least one alert.")
    if len(alerts) > 40:
        return _stream_error("Too many alerts", f"Max 40 (requested: {len(alerts)}).")
    checked: dict[str, tuple[float, str]] = {}
    for raw_epic, spec in alerts.items():
        epic = upper_case(raw_epic)
        level, direction = (spec.get("level"), spec.get("direction")) if isinstance(spec, dict) else (None, None)
        if not isinstance(direction, str) or direction.strip().upper() not in ("ABOVE", "BELOW"):
            return _stream_error("Invalid alert", f"Alert for {epic}: direction must be ABOVE or BELOW.")
        if (number := _positive_number(level)) is None:
            return _stream_error("Invalid alert", f"Alert for {epic}: level must be a positive number.")
        checked[epic] = (number, direction.strip().upper())
    epics = list(checked)
    app = get_app()
    await app.session.ensure_logged_in()
    triggered: list[dict[str, Any]] = []
    triggered_count = 0
    triggered_epics: set[str] = set()
    try:
        async for tick in app.stream.prices(epics, duration=duration_s):
            if auto_close and tick.epic in triggered_epics:
                continue
            if tick.epic not in checked:
                continue
            level, direction = checked[tick.epic]
            mid = (tick.bid + tick.offer) / 2
            hit = (direction == "ABOVE" and mid >= level) or (direction == "BELOW" and mid <= level)
            if hit:
                triggered_count += 1
                if len(triggered) < MAX_ALERT_RESULTS:
                    triggered.append(
                        {
                            "epic": tick.epic,
                            "condition": f"LEVEL_{direction}",
                            "trigger_price": level,
                            "current_price": mid,
                        }
                    )
                triggered_epics.add(tick.epic)
                if auto_close and len(triggered_epics) == len(epics):
                    break
        return {
            "status": "completed",
            "alerts_configured": len(alerts),
            "alerts_triggered": triggered_count,
            "triggered_alerts": triggered,
            "truncated": triggered_count > len(triggered),
            "auto_close": auto_close,
        }
    except Exception as e:  # noqa: BLE001
        return {
            "error": "Alert monitoring failed",
            "code": _error_code(e),
            "message": _error_message(e),
            "alerts_triggered": triggered_count,
            "triggered_alerts": triggered,
        }


_MIN_PORTFOLIO_INTERVAL_S = 1.0
_SNAPSHOT_POSITION_KEYS = (
    "deal_id", "epic", "direction", "size", "open_level", "current_price", "pnl", "currency",
)  # fmt: skip


def _portfolio_snapshot(snapshot: Any) -> dict[str, Any]:
    """One SDK PortfolioSnapshot as tool output: the frozen keys only."""
    return {
        "timestamp": snapshot.timestamp,
        "total_pnl": snapshot.total_pnl,
        "positions": [
            {k: row.get(k) for k in _SNAPSHOT_POSITION_KEYS} for row in snapshot.positions
        ],
    }


@mcp.tool(title="Stream portfolio updates", annotations=_READ_ONLY)
async def cap_stream_portfolio(
    duration_s: StreamDuration = DEFAULT_STREAM_DURATION_S,
    update_interval_s: Annotated[
        float,
        Field(
            description=(
                "Minimum seconds between snapshots (default 5); values below 1 are treated as 1. "
                "Each snapshot re-reads the open positions from the broker."
            )
        ),
    ] = 5.0,
) -> dict[str, Any]:
    """Watch all open positions over a WebSocket for duration_s seconds (default 30, max 600) and
    return snapshots: the first at once, then at most one per update_interval_s as
    prices move (the last 20). Each has total_pnl and, per position, deal_id, epic, direction,
    size, open_level, current_price, pnl and currency; positions_monitored counts
    those open at the start; status no_positions when none. Needs CAP_WS_ENABLED=true; the tool
    timeout must exceed duration_s. Errors come back as data. Up to 3 reconnects after a drop
    (on a new session if the session ended); updates during the gap are lost."""
    if (bad := invalid_duration(duration_s)) is not None:
        return bad
    app = get_app()
    await app.session.ensure_logged_in()
    snapshots: list[dict[str, Any]] = []
    # Every snapshot re-reads GET /positions through the rate limiter that trading shares:
    # never more often than once a second (NaN also becomes 1.0).
    interval = max(_MIN_PORTFOLIO_INTERVAL_S, update_interval_s)
    try:
        async for snapshot in app.stream.portfolio_snapshots(duration=duration_s, interval=interval):
            snapshots.append(_portfolio_snapshot(snapshot))
        if not snapshots:  # the SDK ends at once, without connecting, when nothing is open
            return {"status": "no_positions", "message": "No open positions.", "positions": []}
        return {
            "status": "completed",
            "duration_s": duration_s,
            "positions_monitored": len(snapshots[0]["positions"]),
            "snapshots_collected": len(snapshots),
            "snapshots": snapshots[-20:],
        }
    except Exception as e:  # noqa: BLE001
        return {
            "error": "Portfolio streaming failed",
            "code": _error_code(e),
            "message": _error_message(e),
            "snapshots_before_error": len(snapshots),
            "snapshots": snapshots[-20:],
        }


# ============================================================
# Resources (read-only)
# ============================================================


def _bundle_problem() -> dict[str, Any] | None:
    """What a resource returns instead of its data while the bundle reports a form problem."""
    problem = bundle_error()
    return None if problem is None else {"error": "CONFIG_INVALID", "message": problem}


@mcp.resource("cap://status")
async def cap_status_resource() -> dict[str, Any]:
    """Server + session status snapshot."""
    if (problem := _bundle_problem()) is not None:
        return problem
    app = get_app()
    status = app.session.get_status()
    policy = app.risk_policy
    return {
        "server": {"name": "Capital.com MCP (unofficial)", "version": _version()},
        "session": status.model_dump(),
        "risk": {
            "trading_enabled": policy.allow_trading,
            "allowed_epics": list(policy.allowed_epics),
            "allowlist_mode": "ALL" if "ALL" in policy.allowed_epics else "SPECIFIC",
        },
    }


def _orders_today(now: datetime) -> int | None:
    """Orders counted today (UTC) in the SDK state file: the counter the daily limit checks.

    One counter per state file, shared by demo and live; a count stored for another day is 0.
    None when the count cannot be read: the file cannot be opened or decoded, is no JSON
    object, or holds an order count the SDK refuses. The policy of a running server stays
    readable (a server started with a state file it cannot read fails earlier, while the SDK
    loads the saved login). For a file that cannot be opened and for a refused count, a preview
    or an order ends with the SDK's error, which names the file.
    """
    from capital_cli.core.state import get_state_store

    store = get_state_store()
    try:
        count = store.get_order_count(now.date().isoformat())
    except Exception:  # noqa: BLE001 - whatever the read raises: unknown, not 0
        return None
    if not isinstance(count, int) or isinstance(count, bool) or _holds_no_object(store.path):
        return None
    return count


def _holds_no_object(path: Path) -> bool:
    """True when `path` holds JSON that is no object. The SDK reads such a state file as one
    without an order count; a missing file and one that is no JSON count as empty there too,
    and stay 0 here."""
    try:
        return not isinstance(json.loads(path.read_text()), dict)
    except (OSError, ValueError, RecursionError):
        return False


def _next_utc_midnight(now: datetime) -> str:
    midnight = datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)
    return midnight.isoformat().replace("+00:00", "Z")


_LIMIT_NAMES = ("max_position_size", "max_working_order_size", "max_open_positions", "max_orders_per_day")


@mcp.resource("cap://risk-policy")
async def cap_risk_policy_resource() -> dict[str, Any]:
    """Active risk-management policy: limits with their source, today's order count, streaming."""
    if (problem := _bundle_problem()) is not None:
        return problem
    app = get_app()
    policy = app.risk_policy
    now = datetime.now(UTC)
    return {
        "trading_enabled": policy.allow_trading,
        "two_phase_execution": True,
        "description": "All trades require preview -> explicit execution",
        "preview_reuse": str(policy.preview_reuse),
        "allowlist": {
            "mode": "ALL" if "ALL" in policy.allowed_epics else "SPECIFIC",
            "epics": list(policy.allowed_epics),
        },
        "limits": {
            "max_position_size": policy.max_position_size,
            "max_working_order_size": policy.max_working_order_size,
            "max_open_positions": policy.max_open_positions,
            "max_orders_per_day": policy.max_orders_per_day,
        },
        "effective_limits": {
            name: {"value": getattr(policy, name), "source": policy.limit_sources[name]}
            for name in _LIMIT_NAMES
        },
        "orders_today": _orders_today(now),
        "orders_reset_at_utc": _next_utc_midnight(now),
        "streaming_enabled": bool(app.config.cap_ws_enabled),
        "preview_ttl_s": int(app.config.cap_preview_cache_ttl_s),
        "environment": app.config.cap_env.value,
        "require_explicit_confirm": policy.require_explicit_confirm,
        "dry_run": policy.dry_run,
    }


@mcp.resource("cap://allowed-epics")
async def cap_allowed_epics_resource() -> dict[str, Any]:
    """Trading allowlist."""
    if (problem := _bundle_problem()) is not None:
        return problem
    policy = get_app().risk_policy
    epics = list(policy.allowed_epics)
    has_wildcard = "ALL" in epics
    return {
        "mode": "ALL" if has_wildcard else "SPECIFIC",
        "allowed_epics": epics,
        "count": len(epics),
        "trading_enabled": policy.allow_trading,
    }


@mcp.resource("cap://market-cache/{epic}")
async def cap_market_cache_resource(epic: str) -> dict[str, Any]:
    """Live market details for an EPIC (no real cache)."""
    if (problem := _bundle_problem()) is not None:
        return problem
    epic = upper_case(epic)
    app = get_app()
    await app.session.ensure_logged_in()
    data = await app.markets.get(epic)
    snapshot = data.get("snapshot", {})
    instrument = data.get("instrument", {})
    dealing = data.get("dealingRules") or instrument.get("dealingRules") or {}
    return {
        "epic": epic,
        "instrument_name": instrument.get("name"),
        "instrument_type": instrument.get("type"),
        "snapshot": {
            "market_status": snapshot.get("marketStatus"),
            "bid": snapshot.get("bid"),
            "offer": snapshot.get("offer"),
            "update_time": snapshot.get("updateTime"),
        },
        "dealing": {
            "min_size": dealing.get("minDealSize", {}).get("value"),
            "max_size": dealing.get("maxDealSize", {}).get("value"),
            "min_step": dealing.get("minStepDistance", {}).get("value"),
        },
    }


# ============================================================
# Prompts (workflow guidance; return plain strings for FastMCP 4)
# ============================================================


_BAD_LOOKBACK = (
    "# Lookback needed\n\n"
    f"lookback_periods must be between 1 and {_MAX_CANDLES}. "
    "Call this prompt again with a value such as `lookback_periods=24`.\n\n---\n"
    "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
)


@mcp.prompt()
async def market_scan(
    watchlist_id: str = "",
    timeframe: str = "HOUR",
    lookback_periods: int = 24,
) -> str:
    """
    Market scan workflow - Analyze markets in a watchlist.

    This prompt guides you through scanning markets for trading opportunities.
    It fetches a watchlist, retrieves price data for each market, and prompts
    you to analyze the data for patterns and opportunities.

    Args:
        watchlist_id: ID of watchlist to scan (leave empty to list all watchlists first)
        timeframe: Price resolution (MINUTE, MINUTE_5, HOUR, DAY) - default: HOUR
        lookback_periods: Number of candles to fetch (1-1000) - default: 24

    Workflow:
    1. If watchlist_id is empty, first call cap_watchlists_list to choose one
    2. Call cap_watchlists_get to get markets in the watchlist
    3. For each market, call cap_market_prices to get historical data
    4. Analyze the price data for trading opportunities
    5. Optionally check cap_market_sentiment for client positioning

    Example usage:
    - "Scan my watchlist for trading setups"
    - "Analyze markets in watchlist abc123 over the last day"
    """
    if not 1 <= lookback_periods <= _MAX_CANDLES:
        return _BAD_LOOKBACK
    if not watchlist_id:
        return (
            "# Market Scan Workflow\n\n"
            "Let's scan your watchlist for trading opportunities.\n\n"
            "**Step 1: Select Watchlist**\n"
            "First, let's get your watchlists. Call the `cap_watchlists_list` tool "
            "to see all available watchlists, then provide the watchlist ID you want to scan.\n\n"
            "**Parameters for next steps:**\n"
            f"- Timeframe: {timeframe}\n"
            f"- Lookback periods: {lookback_periods}\n\n"
            "After you have a watchlist ID, use this prompt again with the watchlist_id parameter."
            "\n\n---\n"
            "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
        )

    return (
        "# Market Scan Workflow\n\n"
        f"Scanning watchlist: **{watchlist_id}**\n"
        f"Timeframe: **{timeframe}** | Lookback: **{lookback_periods} periods**\n\n"
        "**Step 2: Get Watchlist Markets**\n"
        f"Call `cap_watchlists_get` with watchlist_id='{watchlist_id}' "
        "to get the list of markets.\n\n"
        "**Step 3: Fetch Price Data**\n"
        "For each market (EPIC) in the watchlist:\n"
        f"- Call `cap_market_prices` with resolution='{timeframe}' and max={lookback_periods}\n"
        "- Collect OHLC data for analysis\n\n"
        "**Step 4: Technical Analysis**\n"
        "Analyze the price data for each market:\n"
        "- Identify trends (uptrend, downtrend, ranging)\n"
        "- Check for support/resistance levels\n"
        "- Look for chart patterns (breakouts, reversals)\n"
        "- Calculate key metrics (volatility, momentum)\n\n"
        "**Step 5: Sentiment Check (Optional)**\n"
        "For interesting markets, call `cap_market_sentiment` (market_id = the EPIC) to see "
        "how other clients are positioned (long vs short %).\n\n"
        "**Output Format:**\n"
        "Provide a summary table with:\n"
        "- Market name & EPIC\n"
        "- Current price & trend direction\n"
        "- Key levels (support/resistance)\n"
        "- Trading opportunity rating (Low/Medium/High)\n"
        "- Brief rationale\n\n"
        "Focus on actionable insights and clear opportunity identification."
        "\n\n---\n"
        "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
    )


@mcp.prompt()
async def trade_proposal(
    epic: str,
    direction: str = "BUY",
    thesis: str = "",
    risk_percent: float = 1.0,
) -> str:
    """
    Trade proposal workflow - Design a trade with proper risk management.

    This prompt guides you through creating a trade proposal with entry,
    stop loss, and take profit levels. It uses preview to validate the trade
    WITHOUT executing it.

    Args:
        epic: Market EPIC to trade (e.g., SILVER, GOLD, BTCUSD)
        direction: Trade direction (BUY or SELL) - default: BUY
        thesis: Your trading thesis/reasoning
        risk_percent: Risk as % of account balance (default: 1.0%)

    Workflow:
    1. Call cap_market_get to fetch market details and dealing rules
    2. Calculate position size based on risk_percent and stop loss distance
    3. Call cap_trade_preview_position to validate the trade
    4. Return the preview_id for potential execution (DO NOT execute yet)

    Example usage:
    - "Propose a trade for SILVER"
    - "Create a trade proposal for buying GOLD with 2% risk"
    """
    direction_upper = direction.upper()
    if direction_upper not in ["BUY", "SELL"]:
        return (
            f"# Trade Proposal Error\n\n"
            f"Invalid direction: '{direction}'. Must be 'BUY' or 'SELL'."
            "\n\n---\n"
            "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
        )

    thesis_section = f"\n**Trading Thesis:**\n{thesis}\n" if thesis else ""

    return (
        "# Trade Proposal Workflow\n\n"
        "\n> **Safety:** trades are **two-phase** — `preview` validates, then "
        "`execute` with `confirm=true` places the order. Never skip the preview.\n"
        f"**Market:** {epic}\n"
        f"**Direction:** {direction_upper}\n"
        f"**Risk:** {risk_percent}% of account balance\n"
        f"{thesis_section}\n"
        "---\n\n"
        "**Step 1: Fetch Market Details**\n"
        f"Call `cap_market_get` with epic='{epic}' to get:\n"
        "- Current bid/offer prices\n"
        "- Dealing rules (min/max size, increments)\n"
        "- Market status (open/closed)\n"
        "- Margin factor, if the broker's instrument data includes it\n\n"
        "**Step 2: Calculate Position Size**\n"
        "Based on your risk management:\n"
        f"1. Account balance × {risk_percent}% = risk amount in currency\n"
        "2. Determine stop loss distance (e.g., support/resistance level)\n"
        "3. Position size = risk amount ÷ stop loss distance\n"
        "4. Round size to market's minSizeIncrement\n"
        "5. Ensure size is between minDealSize and maxDealSize\n\n"
        "**Step 3: Define Stop Loss & Take Profit**\n"
        "- **Stop Loss:** Technical level or fixed distance\n"
        "  - For BUY: below current price (e.g., support level)\n"
        "  - For SELL: above current price (e.g., resistance level)\n"
        "- **Take Profit:** Risk/reward ratio (e.g., 2:1 or 3:1)\n"
        "  - Target = Entry ± (Stop distance × reward ratio)\n\n"
        "**Step 4: Preview the Trade**\n"
        f"Call `cap_trade_preview_position` with:\n"
        f"- epic: '{epic}'\n"
        f"- direction: '{direction_upper}'\n"
        "- size: calculated size\n"
        "- stop_level: your stop loss price\n"
        "- profit_level: your take profit price\n\n"
        "**Step 5: Review Preview Results**\n"
        "The preview returns:\n"
        "- `checks` and `all_checks_passed` (trading enabled, EPIC allowed, daily order limit, "
        "size against the dealing rules and the server's size limit; must all pass)\n"
        "- `estimated_entry` and `estimated_risk_notes`\n"
        "- **preview_id** and `expires_in_seconds` (save the preview_id for execution)\n"
        "- the account marker (demo or live)\n\n"
        "The preview does NOT return a margin requirement or profit/loss figures, and it does not "
        "check your stop and profit levels: the broker checks those only when the trade is "
        "executed. Work out risk and reward yourself from your entry, stop and target.\n\n"
        "**Important Safety Notes:**\n"
        "- This workflow does NOT execute the trade\n"
        "- The preview_id is valid for about 2 minutes by default (`CAP_PREVIEW_CACHE_TTL_S`)\n"
        "- Review all details before considering execution\n"
        "- Use the 'execute_trade' prompt with the preview_id to execute\n\n"
        "**Output Format:**\n"
        "Present the trade proposal as:\n"
        "```\n"
        f"Market: {epic}\n"
        f"Direction: {direction_upper}\n"
        "Account: [demo/live, from the preview]\n"
        "Entry: [estimated_entry from the preview]\n"
        "Stop Loss: [price] ([distance] points, [risk %]%)\n"
        "Take Profit: [price] ([distance] points, [reward:risk ratio])\n"
        "Position Size: [size] units\n"
        "Risk: [your own calculation, currency amount]\n"
        "Reward: [your own calculation, currency amount]\n"
        "Preview ID: [uuid]\n"
        "Risk Checks: [✅/❌ per check, all_checks_passed]\n"
        "```"
        "\n\n---\n"
        "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
    )


@mcp.prompt()
async def execute_trade(preview_id: str = "") -> str:
    """
    Execute trade workflow - Execute a previewed trade safely.

    This prompt guides you through executing a trade that was previously
    previewed. It includes confirmation polling and proper error handling.

    Args:
        preview_id: Preview ID from the trade_proposal workflow; needed to execute (without
            it the prompt explains how to get one)

    Workflow:
    1. Verify preview_id is provided
    2. Call cap_trade_execute_position with the preview_id and confirm=true
    3. Poll for confirmation using cap_trade_confirm_wait or cap_trade_confirm_get
    4. Report final status (ACCEPTED or REJECTED with reason)

    Safety notes:
    - Requires trading on (CAP_ALLOW_TRADING=true; in the Claude Desktop extension: Allow trading)
    - Requires the EPIC in the allowlist (CAP_ALLOWED_EPICS; in the extension: Allowed EPICs)
    - The allowlist, daily order limit and size limit are checked again at execute
    - Preview must not be expired (2-minute TTL)
    - This WILL place a real trade with the broker

    Example usage:
    - "Execute the previewed trade"
    - "Place the trade with preview ID abc-123-def"
    """
    if not preview_id:
        return (
            "# Execute Trade Workflow - Missing Preview ID\n\n"
            "⚠️ **Error:** preview_id is required.\n\n"
            "**How to get a preview_id:**\n"
            "1. Use the `trade_proposal` prompt to create a trade proposal\n"
            "2. That workflow will call `cap_trade_preview_position`\n"
            "3. The preview returns a preview_id (valid for about 2 minutes by default, `CAP_PREVIEW_CACHE_TTL_S`)\n"
            "4. Use that preview_id with this prompt to execute\n\n"
            "**Example workflow:**\n"
            "```\n"
            "User: Propose a trade for SILVER\n"
            "Assistant: [uses trade_proposal prompt, gets preview_id: 'abc-123']\n"
            "User: Execute that trade\n"
            "Assistant: [uses execute_trade prompt with preview_id='abc-123']\n"
            "```"
            "\n\n---\n"
            "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
        )

    return (
        "# Execute Trade Workflow\n\n"
        "\n> **Safety:** trades are **two-phase** — `preview` validates, then "
        "`execute` with `confirm=true` places the order. Never skip the preview.\n"
        f"**Preview ID:** {preview_id}\n\n"
        "⚠️ **DANGER: This workflow will place a REAL trade with the broker.**\n\n"
        "**Pre-Execution Checklist:**\n"
        "- [ ] Trading is enabled (CAP_ALLOW_TRADING=true; in the Claude Desktop extension: "
        "Allow trading)\n"
        "- [ ] Market EPIC is in the allowlist (CAP_ALLOWED_EPICS; in the extension: Allowed EPICs)\n"
        "- [ ] Preview is not expired (a preview lasts about 2 minutes by default, `CAP_PREVIEW_CACHE_TTL_S`)\n"
        "- [ ] Trade details were reviewed and approved by user\n"
        "- [ ] Risk management is appropriate\n\n"
        "**Step 1: Execute Position**\n"
        f"Call `cap_trade_execute_position` with:\n"
        f"- preview_id: '{preview_id}'\n"
        "- confirm: true\n"
        "- wait_for_confirm: true (recommended)\n\n"
        "This will:\n"
        "1. Validate the preview_id is still valid\n"
        "2. Re-check trading enabled, dry-run, confirm=true, the checks recorded with the "
        "preview, the account, the open-position limit and, against the CURRENT settings, the "
        "allowlist, the daily order limit and the size limit (a preview made earlier, or before "
        "a settings change, can be refused now)\n"
        "3. Submit the order to Capital.com broker\n"
        "4. Return `dealReference`, the `confirmation` and the account marker (demo or live)\n"
        "5. Poll for the confirmation (if wait_for_confirm=true)\n\n"
        "**Step 2: Confirmation Status**\n"
        "The `confirmation` holds the broker's answer:\n"
        "- **ACCEPTED** (`dealStatus`): the order was accepted\n"
        "  - `confirmation.dealId` is the ORDER id, not the position id\n"
        "  - the position's id is the result's `position_deal_id`, present only when the order "
        "opened a new position (absent if it only reduced or closed an existing one, or "
        "there is no confirmation)\n"
        "  - level and size as the broker reports them\n"
        "- **REJECTED:** Trade rejected by broker\n"
        "  - reason: Why it was rejected (e.g., insufficient margin, market closed)\n"
        "- **TIMEOUT** (no confirmation in time) is ambiguous: the trade may still have gone "
        "through. Check `cap_trade_positions_list` before trying anything again; "
        "`cap_trade_confirm_get` with the dealReference reads the confirmation once.\n\n"
        "**Step 3: Post-Execution Actions**\n"
        "If ACCEPTED:\n"
        "- Call `cap_trade_positions_get` with `position_deal_id` (NOT `confirmation.dealId`) "
        "to see position details; if there is no `position_deal_id` (the order did not open a new "
        "position), use `cap_trade_positions_list` to see what is open\n"
        "- Verify stop loss and take profit were set correctly\n"
        "- Record the trade in your trading journal\n\n"
        "If REJECTED:\n"
        "- Review the rejection reason\n"
        "- Check account balance and margin\n"
        "- Verify market is open\n"
        "- Create a new preview if you want to try again\n\n"
        "**Error Handling:**\n"
        "Possible errors:\n"
        "- `TRADING_DISABLED`: trading is off (CAP_ALLOW_TRADING; in the Claude Desktop "
        "extension: Allow trading)\n"
        "- `DRY_RUN_ENABLED`: dry-run mode (CAP_DRY_RUN=true) blocks every execution; "
        "never suggest turning dry-run off: it is the user's configuration decision\n"
        "- `CONFIRM_REQUIRED`: the call was made without confirm=true\n"
        "- `EPIC_NOT_ALLOWED`: the market is not in the allowlist now (CAP_ALLOWED_EPICS; in "
        "the extension: Allowed EPICs)\n"
        "- `RISK_LIMIT`: a configured limit stopped the order (the open-position limit, or the "
        "daily order limit or size limit checked again at execute); do not retry. Raising a "
        "limit is a configuration decision, and on a live account it is real money\n"
        "- `PREVIEW_CHECKS_FAILED`: the preview did not pass all its checks, for example the "
        "failed check `daily_order_limit` (the daily order limit is reached); no new order is "
        "possible until the limit resets (UTC day) or the limit is changed in configuration\n"
        "- `PREVIEW_EXPIRED`: Preview is older than its lifetime (about 2 minutes by default, `CAP_PREVIEW_CACHE_TTL_S`)\n"
        "- `PREVIEW_ALREADY_USED`: This preview was already executed — create a new preview\n"
        "- `PREVIEW_NOT_FOUND`: Invalid preview_id\n"
        "- `PREVIEW_ACCOUNT_MISMATCH`: the preview was made on another account; switch back to "
        "that account or create a new preview\n"
        "- `UPSTREAM_ERROR`: Broker API error\n\n"
        "**Output Format:**\n"
        "Report execution result clearly:\n"
        "```\n"
        "✅ TRADE EXECUTED SUCCESSFULLY\n"
        "Account: [demo/live marker]\n"
        "Position ID: [position_deal_id]\n"
        "Order ID: [confirmation.dealId]\n"
        "Market: [epic]\n"
        "Direction: [BUY/SELL]\n"
        "Size: [size] units\n"
        "Entry Price: [level]\n"
        "Stop Loss: [stop_level]\n"
        "Take Profit: [profit_level]\n"
        "Status: ACCEPTED\n"
        "```\n\n"
        "OR:\n\n"
        "```\n"
        "❌ TRADE REJECTED\n"
        "Reason: [broker rejection reason]\n"
        "Status: REJECTED\n"
        "```"
        "\n\n---\n"
        "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
    )


@mcp.prompt()
async def position_review() -> str:
    """
    Position review workflow - Analyze current positions and orders.

    This prompt guides you through reviewing open positions and working orders,
    identifying exposures, and suggesting adjustments. It does NOT execute
    any trades - it's purely analytical.

    No arguments required - reviews all current positions and orders.

    Workflow:
    1. Call cap_trade_positions_list to get all open positions
    2. Call cap_trade_orders_list to get all working orders
    3. For each position, calculate P&L, risk, and exposure
    4. Identify correlations and concentration risks
    5. Suggest potential adjustments (WITHOUT executing them)

    Example usage:
    - "Review my current positions"
    - "Analyze my portfolio exposure"
    - "Show me my open trades and their status"
    """
    return (
        "# Position Review Workflow\n\n"
        "\n> **Safety:** this is read-only. Any follow-up trade must go through "
        "the two-phase `preview` → `execute` flow.\n"
        "Let's analyze your current trading positions and orders.\n\n"
        "**Step 1: Fetch Open Positions**\n"
        "Call `cap_trade_positions_list` to get all open positions.\n\n"
        "For each position, extract:\n"
        "- deal_id & market (EPIC)\n"
        "- Direction (BUY/SELL)\n"
        "- Size & entry level (price)\n"
        "- Unrealized P&L\n"
        "- Stop loss & take profit levels\n\n"
        "Each list entry also carries the market's current `market.bid` / `market.offer` "
        "(the closing side is the bid for BUY, the offer for SELL); `cap_trade_positions_get` "
        "with its deal_id shows one position, `cap_market_get` the full market.\n\n"
        "**Step 2: Fetch Working Orders**\n"
        "Call `cap_trade_orders_list` to get all pending orders.\n\n"
        "For each order, extract:\n"
        "- order_id & market (EPIC)\n"
        "- Direction (BUY/SELL)\n"
        "- Size & trigger level\n"
        "- Order type (LIMIT/STOP)\n"
        "- Good till date\n\n"
        "**Step 3: Calculate Key Metrics**\n\n"
        "*Per Position:*\n"
        "- P&L (currency and %)\n"
        "- Risk (distance to stop loss in currency)\n"
        "- Reward (distance to take profit in currency)\n"
        "- Days held (if the position shows when it was opened)\n"
        "- Status (winning/losing, at risk/safe)\n\n"
        "*Portfolio Level:*\n"
        "- Total unrealized P&L\n"
        "- Total capital at risk (sum of all stop loss distances)\n"
        "- Largest winning position\n"
        "- Largest losing position\n"
        "- Net directional exposure (net long/short across all positions)\n\n"
        "**Step 4: Risk Analysis**\n\n"
        "*Check for:*\n"
        "- **Concentration Risk:** Too much exposure to one market\n"
        "- **Correlation Risk:** Multiple positions in correlated markets\n"
        "  - (e.g., GOLD and SILVER often move together)\n"
        "- **Directional Bias:** Are you heavily long or short overall?\n"
        "- **Stop Loss Coverage:** Are all positions protected?\n"
        "- **Profit Target Coverage:** Do all positions have take profits?\n\n"
        "**Step 5: Position Health Check**\n\n"
        "For each position, assess:\n"
        "- ✅ **Healthy:** In profit, stop loss at breakeven or better\n"
        "- ⚠️ **At Risk:** Near stop loss, or stop too wide\n"
        "- 🔍 **Needs Attention:** No stop loss, or profit target hit\n"
        "- ❌ **Losing:** Underwater, stop loss not adjusted\n\n"
        "**Step 6: Adjustment Suggestions**\n\n"
        "*Potential actions (DO NOT execute):*\n"
        "- Move stop loss to breakeven on winning positions\n"
        "- Tighten stop loss if trade is going your way\n"
        "- Close losing positions if thesis invalidated\n"
        "- Take partial profits on large winners\n"
        "- Cancel stale working orders\n"
        "- Reduce exposure in correlated markets\n\n"
        "**Step 7: Market Context (Optional)**\n\n"
        "For key positions:\n"
        "- Call `cap_market_sentiment` (market_id = the EPIC) to see client positioning\n"
        "- Call `cap_market_prices` to check recent price action\n"
        "- Consider if stop loss is at a logical level\n\n"
        "**Output Format:**\n\n"
        "```\n"
        "# Portfolio Summary\n"
        "Total Open Positions: [count]\n"
        "Total Working Orders: [count]\n"
        "Total Unrealized P&L: [amount] ([%])\n"
        "Capital at Risk: [amount]\n"
        "Net Exposure: [net long/short description]\n\n"
        "# Position Details\n\n"
        "## Position 1: [EPIC] [BUY/SELL] [size]\n"
        "Entry: [price] | Current: [price] | P&L: [amount] ([%])\n"
        "Stop: [price] (Risk: [amount]) | Target: [price] (Reward: [amount])\n"
        "Status: [✅/⚠️/🔍/❌] [description]\n"
        "Suggestion: [specific action recommendation]\n\n"
        "[... repeat for each position ...]\n\n"
        "# Working Orders\n\n"
        "## Order 1: [EPIC] [type] [direction] @ [trigger_price]\n"
        "Size: [size] | Expires: [date]\n"
        "Status: [active/stale]\n"
        "Suggestion: [keep/cancel/adjust]\n\n"
        "[... repeat for each order ...]\n\n"
        "# Risk Assessment\n"
        "Concentration: [assessment]\n"
        "Correlation: [assessment]\n"
        "Directional Bias: [assessment]\n"
        "Stop Loss Coverage: [% of positions protected]\n\n"
        "# Recommended Actions\n"
        "1. [Priority action 1]\n"
        "2. [Priority action 2]\n"
        "3. [Priority action 3]\n"
        "```\n\n"
        "**Important Notes:**\n"
        "- This workflow is READ-ONLY and analytical\n"
        "- No trades will be executed automatically\n"
        "- All suggestions require user approval before execution\n"
        "- Use appropriate tools (cap_trade_positions_close, etc.) to act on suggestions"
        "\n\n---\n"
        "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
    )


_NON_POSITIVE_DURATION = (
    "# Duration needed\n\n"
    "duration_minutes must be a positive number (maximum 10 minutes). "
    "Call this prompt again with a duration such as `duration_minutes=1.0`.\n\n---\n"
    "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
)


def _limit_minutes(requested: float) -> tuple[float, str]:
    """Limit a prompt's duration to the stream maximum; the notice says when it did."""
    limit = MAX_STREAM_DURATION_S / 60
    if not math.isfinite(requested) or requested < 1 / 60:
        return 0.0, ""  # callers answer with the "positive duration needed" message
    if requested > limit:
        return limit, (
            f"> Requested {requested:g} minutes exceeds the {limit:g}-minute stream maximum; "
            f"limited to {limit:g} minutes — run consecutive streams for longer monitoring.\n\n"
        )
    return requested, ""


_EPIC_SHAPE = re.compile(r"^[A-Z0-9][A-Z0-9._-]*$")
_MAX_PROMPT_EPICS = 40
_TOKEN_SPLIT = re.compile(r"[\s,;]+")


def _parse_epics(value: Any) -> tuple[list[str], list[str]]:
    """EPICs from plain text ("GOLD, SILVER"), a JSON list or a list.

    Returns (epics, bad_tokens): upper-cased, de-duplicated in order. A token that is not
    shaped like an EPIC (letters, digits, '.', '_', '-') is never guessed at: it is
    returned in bad_tokens.
    """
    if value is None:
        return [], []
    tokens: list[str]
    if isinstance(value, str):
        text = value.strip()
        parsed: Any = None
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
        if isinstance(parsed, list):
            tokens = [str(item) for item in parsed]
        else:
            tokens = _TOKEN_SPLIT.split(text)
    elif isinstance(value, list):
        tokens = [str(item) for item in value]
    else:
        tokens = [str(value)]
    epics: list[str] = []
    bad: list[str] = []
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        epic = token.upper()
        if not _EPIC_SHAPE.match(epic):
            bad.append(token)
        elif epic not in epics:
            epics.append(epic)
    return epics, bad


def _parse_alert_levels(value: Any) -> tuple[dict[str, float], list[str]]:
    """Alert levels from "EPIC:level, EPIC:level", a JSON object or a dict.

    Entries are separated by commas, semicolons or whitespace ("GOLD: 2050" with a space
    after the colon is one entry). Returns (levels, bad_entries). An entry that is not
    exactly EPIC:level with a valid EPIC and a positive finite number, or an EPIC given
    twice, is never dropped, guessed at or turned into 0: it is returned in bad_entries.
    """
    if value is None:
        return {}, []
    pairs: list[tuple[str, Any, str]] = []  # (epic, raw level, entry as written)
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            try:
                value = json.loads(text)
            except ValueError:
                return {}, [text]
        else:
            for entry in _TOKEN_SPLIT.split(re.sub(r":\s+", ":", text)):
                if not entry:
                    continue
                epic, sep, level_text = entry.partition(":")
                if not sep or ":" in level_text:
                    pairs.append(("", "", entry))
                else:
                    pairs.append((epic, level_text, entry))
    if isinstance(value, dict):
        pairs = [(str(k), v, f"{k}:{v}") for k, v in value.items()]
    elif not isinstance(value, str):
        return {}, [str(value)]
    seen: dict[str, tuple[float, str]] = {}
    bad: list[str] = []
    for raw_epic, raw_level, entry in pairs:
        epic = raw_epic.strip().upper()
        try:
            if isinstance(raw_level, bool):
                raise ValueError("not a number")
            level = float(raw_level)
        except (TypeError, ValueError):
            level = math.nan
        if not _EPIC_SHAPE.match(epic) or not math.isfinite(level) or level <= 0:
            bad.append(entry)
        elif epic in seen:
            bad.append(f"{seen[epic][1]} and {entry} (one alert per EPIC)")
        else:
            seen[epic] = (level, entry)
    return {epic: level for epic, (level, _) in seen.items()}, bad


def _too_many(count: int) -> str:
    return (
        f"⚠️ **{count} markets is too many:** the maximum is {_MAX_PROMPT_EPICS}. "
        "Nothing has been monitored; pick at most 40 and call this prompt again.\n\n"
    )


@mcp.prompt()
async def live_price_monitor(
    epics: list[str] | str | None = None,
    duration_minutes: float = 1.0,
    threshold_percent: float = 1.0,
) -> str:
    """
    Live price monitor - Real-time price tracking with movement alerts (WebSocket streaming).

    Monitor live market prices and flag prices that moved beyond a threshold.
    Uses a WebSocket stream that is collected for the chosen duration and returned at its end.

    Args:
        epics: Market EPICs to monitor, as plain text ("GOLD, SILVER") or a JSON list
            (leave empty to search/select, max 40)
        duration_minutes: How long to monitor (default: 1 minute, max: 10 minutes)
        threshold_percent: Alert when price moves > this % (default: 1.0%)

    Workflow:
    1. Select markets to monitor (or provide EPICs directly)
    2. Fetch initial prices to establish baseline
    3. [STREAM] Subscribe to real-time WebSocket price updates
    4. Display live price board with continuous updates
    5. Alert when any market moves > threshold_percent
    6. Auto-stop after duration_minutes

    Note: Requires CAP_WS_ENABLED=true (in the Claude Desktop extension: Live streaming).
    Capital.com WebSocket sessions last 10 minutes maximum.

    Example usage:
    - "Monitor GOLD and SILVER prices for 2 minutes"
    - "Watch BTC for next 5 minutes, alert on 2% moves"
    - "Track my watchlist in real-time"
    """
    duration_minutes, notice = _limit_minutes(duration_minutes)
    if duration_minutes <= 0:
        return _NON_POSITIVE_DURATION
    epics, bad_tokens = _parse_epics(epics)
    problem = ""
    if bad_tokens:
        problem = (
            "⚠️ **These are not valid EPICs and nothing has been monitored:** "
            + ", ".join(f"`{token}`" for token in bad_tokens)
            + "\n\nAn EPIC is letters, digits, `.`, `_` or `-` (for example `GOLD`); "
            "separate several with commas, semicolons or spaces.\n\n"
        )
    elif len(epics) > _MAX_PROMPT_EPICS:
        problem = _too_many(len(epics))
    if problem or not epics:
        return (
            f"# 📊 Live Price Monitor Workflow\n\n{notice}{problem}"  # noqa: S608 - prompt text, not a query
            "**Real-time price tracking with WebSocket streaming**\n\n"
            "---\n\n"
            "**Step 1: Select Markets**\n"
            "First, choose which markets you want to monitor:\n"
            "- Call `cap_market_search` to find markets by name/category\n"
            "- Or call `cap_watchlists_list` to see your watchlists\n"
            "- Or call `cap_watchlists_get` to get markets from a specific watchlist\n"
            "- Maximum: 40 markets simultaneously\n\n"
            "**Parameters for next steps:**\n"
            f"- Duration: {duration_minutes} minutes\n"
            f"- Alert threshold: {threshold_percent}% price movement\n\n"
            "After you have your EPICs list, use this prompt again with the epics parameter.\n"
            "Example: `live_price_monitor(epics=\"GOLD, SILVER\", duration_minutes=2.0)` "
            '(a JSON list such as `["GOLD", "SILVER"]` works too).'
            "\n\n---\n"
            "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
        )

    return (
        f"# 📊 Live Price Monitor\n\n{notice}"
        f"**Monitoring:** {', '.join(epics[:5])}"
        + (f" (+{len(epics) - 5} more)" if len(epics) > 5 else "")
        + "\n"
        f"**Duration:** {duration_minutes} minutes | "
        f"**Alert threshold:** {threshold_percent}%\n\n"
        "---\n\n"
        "**Step 2: Fetch Initial Prices**\n"
        "Get baseline prices for comparison:\n"
        "- For each EPIC, call `cap_market_prices` with resolution=MINUTE, max=1 and format=full\n"
        "- Record current bid/offer/mid prices\n"
        "- This establishes the starting point for threshold alerts\n\n"
        "**Step 3: [STREAM] Start Real-Time Monitoring**\n"
        f"Call `cap_stream_prices` to start WebSocket streaming:\n"
        f"- epics: {json.dumps(epics)}\n"
        f"- duration_s: {duration_minutes * 60}\n"
        "- duration_s above 600 is refused by the stream tools (longer monitoring = several calls)\n"
        "- update_interval_s: 1.0 (keeps at most one tick per EPIC per second)\n\n"
        "⚡ **How the stream returns:** the call stays open for the whole duration and "
        "returns once, when the stream ends, with the last 100 kept ticks "
        "(your client's tool timeout must be longer than duration_s). Nothing arrives while it runs.\n\n"
        "**When it returns:**\n"
        "- Build the price board from the returned ticks\n"
        "- Calculate % change from the baseline for each market\n"
        f"- **Alert** for any market that moved > {threshold_percent}%\n"
        "- Show the timestamp of the latest tick for each market\n"
        "- If the result has an `error`, report it (for example streaming is off: CAP_WS_ENABLED, in the Claude Desktop extension "
        "Live streaming)\n\n"
        "**Step 4: Present the Price Board**\n"
        "Format the output as a table:\n"
        "```\n"
        "📊 PRICES AT END OF STREAM\n"
        "───────────────────────────────────────\n"
        "EPIC     | Bid      | Offer    | Change\n"
        "───────────────────────────────────────\n"
        "GOLD     | 2,048.50 | 2,049.00 | +0.5% ⚡\n"
        "SILVER   | 27.80    | 27.82    | -0.2%\n"
        "───────────────────────────────────────\n"
        "Last update: HH:MM:SS\n"
        "```\n\n"
        f"⚠️ **Alert format** (when change > {threshold_percent}%):\n"
        "```\n"
        "⚡ PRICE ALERT: GOLD\n"
        f"   Moved {threshold_percent}%+ from baseline\n"
        "   Current: $2,048.50 (was $2,038.00)\n"
        "   Change: +$10.50 (+0.52%)\n"
        "   Time: 14:32:18\n"
        "```\n\n"
        "**Important Notes:**\n"
        f"- ⏱️ Stream auto-stops after {duration_minutes} minutes\n"
        "- 🔄 Reconnects if the connection drops (up to 3 attempts)\n"
        "- 🚫 Requires CAP_WS_ENABLED=true (in the Claude Desktop extension: Live streaming)\n"
        "- 📊 Capital.com sends updates when prices change (not on a fixed interval)\n"
        "\n\n---\n"
        "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
    )


@mcp.prompt()
async def real_time_alerts(
    alert_config: dict[str, float] | str | None = None,
    duration_minutes: float = 1.0,
    auto_stop: bool = True,
) -> str:
    """
    Real-time alerts - Conditional alerts for trading opportunities (WebSocket streaming).

    Set price level alerts and find out which markets reached your targets.
    Uses a WebSocket stream that is checked for the chosen duration and returned at its end.

    Args:
        alert_config: Alert levels per EPIC, as plain text ("GOLD:2050, SILVER:28.5") or a
            JSON object (e.g., {"GOLD": 2050.0, "SILVER": 28.5})
        duration_minutes: Maximum monitoring duration (default: 1 minute)
        auto_stop: Passed to the tool as auto_close (this prompt's default: true; the tool's
            own default is false): true records the first hit per EPIC and stops once every
            alert has hit; false records every qualifying tick for the whole duration.
            It never closes a position.

    Workflow:
    1. Configure alert conditions (price levels for each market)
    2. [STREAM] Subscribe to WebSocket price updates
    3. Check every tick against the alert levels
    4. Report the alerts that triggered when the stream returns
    5. With auto_close, stop early once every alert has triggered

    Note: Requires CAP_WS_ENABLED=true (in the Claude Desktop extension: Live streaming).

    Example usage:
    - "Alert me when GOLD reaches 2050"
    - "Notify when SILVER drops below 28"
    - "Watch breakout levels for BTC and ETH"
    """
    duration_minutes, notice = _limit_minutes(duration_minutes)
    if duration_minutes <= 0:
        return _NON_POSITIVE_DURATION
    alert_config, bad_entries = _parse_alert_levels(alert_config)
    if bad_entries or not alert_config or len(alert_config) > _MAX_PROMPT_EPICS:
        problem = ""
        if bad_entries:
            problem = (
                "⚠️ **These entries are not usable and were not set up:** "
                + ", ".join(f"`{entry}`" for entry in bad_entries)
                + "\n\nEach alert needs one EPIC (letters, digits, `.`, `_`, `-`) and a level "
                "that is a positive number, written `EPIC:level` (for example `GOLD:2050`); "
                "one alert per EPIC; separate alerts with commas, semicolons or spaces. "
                "Nothing has been monitored; fix the entries and call this prompt again.\n\n"
            )
        elif len(alert_config) > _MAX_PROMPT_EPICS:
            problem = _too_many(len(alert_config))
        return (
            f"# ⚡ Real-Time Alerts Setup\n\n{notice}{problem}"
            "**Get notified when markets reach your target levels**\n\n"
            "---\n\n"
            "**Step 1: Identify Target Markets & Levels**\n"
            "Determine which markets you want to monitor and at what price levels:\n\n"
            "1. **Find markets:**\n"
            "   - Call `cap_market_search` to search by name\n"
            "   - Call `cap_market_get` to check current prices\n\n"
            "2. **Define alert levels:**\n"
            "   - Support/resistance levels (technical analysis)\n"
            "   - Psychological levels (round numbers)\n"
            "   - Breakout points\n"
            "   - Previous highs/lows\n\n"
            "**Step 2: Configure Alert Parameters**\n"
            "Decide:\n"
            f"- **Duration:** How long to monitor (default: {duration_minutes} min, max: 10 min)\n"
            f"- **Auto-stop** (`auto_stop`, this prompt's default: {auto_stop}): "
            "the prompt passes it to `cap_stream_alerts` as `auto_close`, whose own "
            "default is false. true records the first hit per EPIC and stops once every "
            "alert has hit; false records every qualifying tick for the whole duration. "
            "It never closes a position.\n\n"
            "**Step 3: Format Alert Configuration**\n"
            "Write `alert_config` as comma-separated `EPIC:level` pairs:\n"
            "```\n"
            "GOLD:2050, SILVER:28.5, BTCUSD:45000\n"
            "```\n"
            'A JSON object such as `{"GOLD": 2050.0, "SILVER": 28.5}` works too.\n\n'
            "Then call this prompt again with the alert_config parameter.\n"
            'Example: `real_time_alerts(alert_config="GOLD:2050", duration_minutes=5.0)`'
            "\n\n---\n"
            "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
        )

    return (
        f"# ⚡ Real-Time Alert Monitoring\n\n{notice}"
        f"**Configured alerts:** {len(alert_config)} markets\n"
        f"**Duration:** {duration_minutes} minutes | "
        f"**Auto-stop (`auto_close`):** {'Yes' if auto_stop else 'No'}\n\n"
        "---\n\n"
        "**Alert Configuration:**\n"
        + "\n".join(
            [f"- {epic}: {level!r}" for epic, level in list(alert_config.items())[:10]]
        )
        + ("\n- ..." if len(alert_config) > 10 else "")
        + "\n\n"
        "**Step 2: Fetch Current Prices**\n"
        "Get current market prices to determine direction:\n"
        "- For each EPIC in alert_config, call `cap_market_get`\n"
        "- Check if current price is above or below alert level\n"
        "- Determine alert direction (ABOVE if currently below, BELOW if currently above); "
        "a level that is already passed hits on the first tick\n\n"
        "**Step 3: [STREAM] Start Alert Monitoring**\n"
        "Call `cap_stream_alerts` with one entry per configured alert:\n"
        "```python\n"
        "alerts = {\n"
        + ",\n".join(
            [
                f'  "{epic}": {{"level": {level!r}, "direction": "ABOVE"}}'
                for epic, level in alert_config.items()
            ]
        )
        + "\n}\n"
        "```\n"
        "Replace ABOVE with BELOW wherever the current price is above the level (Step 2).\n\n"
        f"- duration_s: {duration_minutes * 60}\n"
        "- duration_s above 600 is refused by the stream tools (longer monitoring = several calls)\n"
        f"- auto_close: {'true' if auto_stop else 'false'} "
        "(always pass it explicitly: the tool's own default is false)\n\n"
        "⚡ **While monitoring:**\n"
        "- The call stays open for the whole duration and returns once, when monitoring ends "
        "(your client's tool timeout must be longer than duration_s); nothing arrives while it runs\n"
        "- Each tick's mid price is checked against the alert conditions\n"
        + (
            "- auto_close=true records the first hit per EPIC and returns as soon as every "
            "configured alert has hit (not after the first alert alone)\n"
            if auto_stop
            else "- auto_close=false records every qualifying tick until the duration ends\n"
        )
        + "- It only reports: it never closes a position or places a trade\n\n"
        "**Step 4: Handle Alert Triggers**\n"
        "The result has `alerts_configured`, `alerts_triggered`, `truncated` and "
        "`triggered_alerts` (at most 100), each with `epic`, `condition` "
        "(LEVEL_ABOVE or LEVEL_BELOW), `trigger_price` (your level) and `current_price` "
        "(the mid price at the hit). No timestamp is returned. If the result has an `error`, "
        "report it. For each triggered alert, display:\n"
        "```\n"
        "🚨 ALERT TRIGGERED! 🚨\n"
        "───────────────────────────────────────\n"
        "Market: GOLD\n"
        "Condition: LEVEL_ABOVE 2050.00\n"
        "Current Price: 2050.25\n"
        "───────────────────────────────────────\n"
        "```\n\n"
        "**Optional Next Actions:**\n"
        "After alert triggers:\n"
        "1. ✅ Call `cap_market_get` to get full market details\n"
        "2. ✅ Use `trade_proposal` prompt to design trade entry\n"
        "3. ✅ Check `cap_market_sentiment` for positioning data\n"
        "4. ✅ Review technical levels with `cap_market_prices`\n\n"
        "**Important Notes:**\n"
        "- 🔄 Reconnects if the connection drops (up to 3 attempts)\n"
        "- 📊 Checks mid-price: (bid + offer) / 2\n"
        "- 🚫 Requires CAP_WS_ENABLED=true (in the Claude Desktop extension: Live streaming)\n"
        f"- ⏱️ Max duration: {duration_minutes} minutes (Capital.com limit: 10 min)\n"
        "\n\n---\n"
        "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
    )


@mcp.prompt()
async def live_portfolio_monitor(
    duration_minutes: float = 1.0,
    alert_pnl_threshold: float = 100.0,
) -> str:
    """
    Live portfolio monitor - Track open positions and their P&L over a monitoring window.

    The portfolio stream returns snapshots with each position's current price and the
    broker's profit/loss, plus the total. Flags when total P&L crosses the threshold.

    Args:
        duration_minutes: Monitoring duration (default: 1 minute, max: 10 minutes)
        alert_pnl_threshold: Alert when total P&L exceeds this amount (default: $100)

    Workflow:
    1. Fetch current open positions and their P&L
    2. [STREAM] Hold the portfolio stream open for the duration
    3. Read prices and P&L from its snapshots; compare with the baseline to detect changes
    4. Alert when total P&L crosses the threshold

    Note: Requires CAP_WS_ENABLED=true (in the Claude Desktop extension: Live streaming) and
    active positions.

    Example usage:
    - "Monitor my portfolio P&L for 5 minutes"
    - "Watch positions in real-time, alert at $500 P&L"
    - "Track live portfolio performance"
    """
    duration_minutes, notice = _limit_minutes(duration_minutes)
    if duration_minutes <= 0:
        return _NON_POSITIVE_DURATION
    return (
        f"# 💼 Live Portfolio Monitor\n\n{notice}"
        f"**Duration:** {duration_minutes} minutes | "
        f"**P&L alert threshold:** ${alert_pnl_threshold:,.2f}\n\n"
        "---\n\n"
        "**Step 1: Fetch Open Positions**\n"
        "Get your current portfolio:\n"
        "- Call `cap_trade_positions_list` to get all open positions\n"
        "- Extract: deal IDs, EPICs, directions, sizes, current P&L\n"
        "- If no positions: Cannot monitor empty portfolio\n\n"
        "**Step 2: Note the Baseline**\n"
        "Keep the list of deal IDs and the total P&L from Step 1; the stream needs no EPICs "
        "(it takes them from your open positions).\n\n"
        "**Step 3: [STREAM] Watch the Portfolio**\n"
        "Call `cap_stream_portfolio`:\n"
        f"- duration_s: {duration_minutes * 60}\n"
        "- duration_s above 600 is refused by the stream tools (longer monitoring = several calls)\n"
        "- update_interval_s: 5.0 (at most one snapshot every 5 seconds, the last 20 are returned)\n\n"
        "📊 **What the stream gives you:** the call stays open for the whole duration and "
        "returns once, at the end. Each snapshot has a `timestamp`, the `total_pnl` and, per "
        "position, `deal_id`, `epic`, `direction`, `size`, `open_level`, `current_price` (the "
        "price the position would close at; may be null) and `pnl` (the broker's profit/loss, "
        "in `currency`). If nothing is open it returns `status: no_positions`. Compare the "
        "snapshots with the baseline to see whether a position was opened or closed.\n\n"
        "**Step 3b: Read the P&L**\n"
        "Take each position's `pnl` and the `total_pnl` from the LAST snapshot. A quiet market "
        "sends no new snapshot, so the last one can be older than the end of the stream: show "
        "its `timestamp`.\n"
        f"- **Alert** when `total_pnl` crosses ${alert_pnl_threshold:,.2f}\n\n"
        "**Step 4: Display the Dashboard**\n"
        "Format the last snapshot as a portfolio summary:\n"
        "```\n"
        "💼 PORTFOLIO DASHBOARD\n"
        "═══════════════════════════════════════════════════════\n"
        "Position     | Direction | Size  | P&L       | Status\n"
        "───────────────────────────────────────────────────────\n"
        "GOLD         | BUY       | 0.5   | +$125.50  | ✅\n"
        "SILVER       | SELL      | 2.0   | -$18.20   | 📊\n"
        "BTCUSD       | BUY       | 0.1   | +$230.00  | ⚡\n"
        "───────────────────────────────────────────────────────\n"
        "TOTAL P&L:                         +$337.30  | 🎯\n"
        "═══════════════════════════════════════════════════════\n"
        "P&L as of: 14:32:18 (the snapshot's timestamp)\n"
        "```\n\n"
        "**Status Indicators:**\n"
        "- ✅ Winning (P&L > 0)\n"
        "- 📊 Flat (P&L ≈ 0)\n"
        "- ⚠️ Losing but within risk tolerance\n"
        "- 🔴 Significant loss\n\n"
        f"**Alert Format** (when total P&L crosses ${alert_pnl_threshold:,.2f}):\n"
        "```\n"
        "🎯 P&L THRESHOLD ALERT!\n"
        f"   Total P&L crossed ${alert_pnl_threshold:,.2f}\n"
        "   Current P&L: +$337.30\n"
        "   Time: 14:32:18\n"
        "   Action: Review positions, consider taking profits\n"
        "```\n\n"
        "**Optional Follow-Up Actions:**\n"
        "Based on the P&L (suggest only; closing needs the user's explicit go-ahead and `confirm=true`):\n"
        "1. 💰 **Taking Profits:** `cap_trade_positions_close` closes a position\n"
        "2. 🛑 **Cutting Losses:** Close losing positions before they worsen\n"
        "3. 📊 **Position Details:** Call `cap_trade_positions_get` for specific position\n"
        "4. 🎯 **Adjust Stops:** Update stop losses on running positions\n\n"
        "**Important Notes:**\n"
        "- 📊 P&L is the broker's figure, as of the snapshot's timestamp\n"
        "- 📊 The stream covers all open positions automatically\n"
        "- 🚫 Requires CAP_WS_ENABLED=true (in the Claude Desktop extension: Live streaming) "
        "and active positions\n"
        f"- ⏱️ The stream stops after {duration_minutes} minutes\n"
        "\n\n---\n"
        "_Capital.com MCP (unofficial) — demo account recommended; this is not financial advice._"
    )


# ============================================================
# ChatGPT Deep Research adapters (search / fetch)
# ============================================================


@mcp.tool(title="Search markets (ChatGPT)", annotations=_READ_ONLY)
async def search(
    query: Annotated[str, Field(description="Market name or keyword to search for, e.g. gold or Tesla.")],
) -> dict[str, Any]:
    """Search markets by name and return up to 20 results as {id, title, url}, where id is the
    EPIC and title the instrument name. It exists for clients (such as ChatGPT deep research)
    that require a tool named search with this result shape, and runs the same broker lookup as
    cap_market_search, which returns the full market records and takes more options.
    Read-only."""
    if not query.strip():
        raise ToolError("INVALID_REQUEST: query is required.")
    app = get_app()
    await app.session.ensure_logged_in()
    data = await app.markets.search(query, limit=20)
    results = [
        {
            "id": m.get("epic"),
            "title": m.get("instrumentName") or m.get("epic"),
            "url": f"capitalcom://market/{m.get('epic')}",
        }
        for m in data.get("markets", [])
        if m.get("epic")
    ]
    return {"results": results}


@mcp.tool(title="Fetch market (ChatGPT)", annotations=_READ_ONLY)
async def fetch(
    id: Annotated[str, Field(description="EPIC to fetch, as returned in a search or cap_market_search result.")],
) -> dict[str, Any]:
    """Get one market's details by EPIC as {id, title, text, url, metadata}, where text is the
    full cap_market_get response serialised as JSON. It exists for clients (such as ChatGPT deep
    research) that require a tool named fetch with this result shape; other clients should call
    cap_market_get directly. Read-only."""
    id = upper_case(id)  # noqa: A001 - the public parameter name; an EPIC
    app = get_app()
    await app.session.ensure_logged_in()
    data = await app.markets.get(id)
    instrument = data.get("instrument", {})
    title = instrument.get("name") or id
    return {
        "id": id,
        "title": title,
        "text": json.dumps(data),
        "url": f"capitalcom://market/{id}",
        "metadata": {"type": instrument.get("type")},
    }
