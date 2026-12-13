"""Pure helpers that shrink broker responses into compact, token-cheap shapes."""

from __future__ import annotations

import math
import os
import re
from decimal import Decimal
from typing import Any

from fastmcp.exceptions import ToolError

MAX_STREAM_DURATION_S = 600.0
DEFAULT_STREAM_DURATION_S = 30.0
MAX_ALERT_RESULTS = 100

_PRICE_COLUMNS = ["t", "o", "h", "l", "c", "v"]


def _mid(side: Any) -> float | None:
    """Mid of a {bid, ask} dict; the single present side if one is missing."""
    if not isinstance(side, dict):
        return None
    values = [float(x) for x in (side.get("bid"), side.get("ask")) if x is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 10)


def compact_candles(raw: dict[str, Any], *, epic: str, resolution: str) -> dict[str, Any]:
    """Turn the broker's price-history response into columnar mid-price candles."""
    candles = [
        [
            p.get("snapshotTimeUTC"),
            _mid(p.get("openPrice")),
            _mid(p.get("highPrice")),
            _mid(p.get("lowPrice")),
            _mid(p.get("closePrice")),
            p.get("lastTradedVolume"),
        ]
        for p in raw.get("prices") or []
    ]
    return {
        "epic": epic,
        "resolution": resolution,
        "format": "compact",
        "count": len(candles),
        "columns": list(_PRICE_COLUMNS),
        "candles": candles,
    }


def invalid_duration(duration_s: float) -> dict[str, Any] | None:
    """Error dict when duration_s is outside [1, MAX_STREAM_DURATION_S], else None."""
    if math.isfinite(duration_s) and 1 <= duration_s <= MAX_STREAM_DURATION_S:
        return None
    return {
        "error": "Invalid duration",
        "code": "INVALID_DURATION",
        "message": (
            f"duration_s must be between 1 and {int(MAX_STREAM_DURATION_S)} seconds "
            f"(requested: {duration_s}). Run several shorter streams for longer monitoring."
        ),
    }


def with_account(
    result: dict[str, Any], *, environment: str, account_id: str | None
) -> dict[str, Any]:
    """Copy of result with a top-level account marker; ValueError if it already has one."""
    if "account" in result:
        raise ValueError("result already has an 'account' key")
    return {**result, "account": {"environment": environment, "account_id": account_id}}


# Set to "1" by the install bundle (mcpb/server.py). Not a CAP_* name: the bundle scrubs those.
BUNDLE_MARKER = "CAPITALCOM_MCP_BUNDLE"
# Set by the bundle's start script, next to the marker, when its install form has a problem.
BUNDLE_ERROR = "CAPITALCOM_MCP_BUNDLE_ERROR"
_BUNDLE_ERROR_ADVICE = "Change it in the extension's settings, then restart the extension."
# A problem the form cannot fix (the state folder) carries its own advice, ending like this.
_OWN_ADVICE_END = "then restart the extension."


def bundle_error(env: Any = None) -> str | None:
    """The bundle form problem every call must report, or None.

    Only in the bundle (marker "1", which only its start script sets together with the
    problem): outside it the variable is ignored, so this mode is never entered by accident.
    The form advice is added unless the start script's text already ends with its own.
    """
    env = os.environ if env is None else env
    problem = (env.get(BUNDLE_ERROR) or "").strip()
    if env.get(BUNDLE_MARKER) != "1" or not problem:
        return None
    if problem.endswith(_OWN_ADVICE_END):
        return problem
    text = problem if problem.endswith((".", "!", "?")) else problem + "."
    return f"{text} {_BUNDLE_ERROR_ADVICE}"

# Setting -> (mcpb/manifest.json user_config key, that form field's title). Both size limits
# are one form field. tests/test_mcpb_bundle.py checks the titles against the manifest.
BUNDLE_FORM_FIELDS: dict[str, tuple[str, str]] = {
    "CAP_MAX_ORDERS_PER_DAY": ("cap_max_orders_per_day", "Max orders per day"),
    "CAP_MAX_POSITION_SIZE": ("cap_max_order_size", "Max order size"),
    "CAP_MAX_WORKING_ORDER_SIZE": ("cap_max_order_size", "Max order size"),
    "CAP_MAX_OPEN_POSITIONS": ("cap_max_open_positions", "Max open positions"),
    "CAP_WS_ENABLED": ("cap_ws_enabled", "Live streaming"),
    "CAP_ALLOW_TRADING": ("cap_allow_trading", "Allow trading"),
    "CAP_ALLOWED_EPICS": ("cap_allowed_epics", "Allowed EPICs"),
    "CAP_DEFAULT_ACCOUNT_ID": ("cap_default_account_id", "Default account ID"),
}
# Settings whose hint also says, on live, that the account is real money: the limits and the
# two trading gates.
_MONEY_LIMITS = frozenset(BUNDLE_FORM_FIELDS) - {"CAP_WS_ENABLED", "CAP_DEFAULT_ACCOUNT_ID"}
_REAL_MONEY = "This is a real-money account."


def named_settings(message: str) -> list[str]:
    """The settings of BUNDLE_FORM_FIELDS that `message` names, in the order they appear."""
    found = {
        m.start(): name
        for name in BUNDLE_FORM_FIELDS
        if (m := re.search(rf"\b{name}\b", message)) is not None
    }
    return [found[i] for i in sorted(found)]


def setting_hint(message: str, *, in_bundle: bool, live: bool, scan: str | None = None) -> str:
    """`message` plus where to change the setting(s) it names.

    In the bundle: one sentence naming the install-form field(s). On live, a message that
    names a limit or a trading gate (CAP_ALLOW_TRADING, CAP_ALLOWED_EPICS) also says the
    account is real money (in or out of the bundle). Setting
    names are looked for in `scan` (default: `message`); a caller passes only the server's
    own text there, so a name inside caller- or broker-supplied text never adds a hint.
    """
    named = named_settings(message if scan is None else scan)
    if not named:
        return message
    extra = []
    if in_bundle:
        titles = " and ".join(f'"{t}"' for t in dict.fromkeys(BUNDLE_FORM_FIELDS[n][1] for n in named))
        extra.append(f"In the Claude Desktop extension, change {titles} in the extension's settings.")
    if live and _MONEY_LIMITS.intersection(named):
        extra.append(_REAL_MONEY)
    extra = [s for s in extra if s not in message]  # never twice
    if not extra:
        return message
    text = message.rstrip()
    if not text.endswith((".", "!", "?")):
        text += "."
    return " ".join([text, *extra])


_SMALL_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?[eE]-\d{1,2}(?!\w|\.\d)", re.ASCII)
_PLAIN_FLOOR = -30  # smallest magnitude (adjusted exponent) written out; keeps the text short


def _plain(match: re.Match[str]) -> str:
    number = Decimal(match.group())
    return format(number, "f") if number.adjusted() >= _PLAIN_FLOOR else match.group()


def plain_decimals(text: str) -> str:
    """`text` with numbers such as 5e-05 written as plain decimals (0.00005).

    Only a short expansion is written out (exponent of at most two digits, not below 1e-30);
    anything smaller, and any longer exponent, is left as it is.
    """
    return _SMALL_NUMBER.sub(_plain, text)


_EXCLUSIVE_SIDES = (
    ("stop_level", "stop_distance"),
    ("profit_level", "profit_distance"),
)


def require_exclusive_inputs(values: dict[str, Any]) -> None:
    """Refuse a stop or take-profit level given together with a distance for the same side.

    The wording is the SDK risk engine's `exclusive_inputs` preview check, so a preview and an
    amend refuse the same input in the same words.
    """
    conflicts = [
        f"{level} cannot be combined with {distance}; give only one."
        for level, distance in _EXCLUSIVE_SIDES
        if values.get(level) is not None and values.get(distance) is not None
    ]
    if conflicts:
        raise ToolError(f"INVALID_REQUEST: {' '.join(conflicts)}")


def require_changes(fields: dict[str, Any], *, tool: str) -> None:
    """Refuse locally when every field is None (nothing to change); falsy real values count."""
    if all(v is None for v in fields.values()):
        raise ToolError(
            f"INVALID_REQUEST: {tool} needs at least one field to change: "
            f"{', '.join(fields)}."
        )


def position_deal_id(result: dict[str, Any]) -> str | None:
    """The id of the position a market order OPENED, else None.

    ``confirmation.dealId`` is the ORDER id, which cap_trade_positions_get does not
    accept. An id is returned only for an ACCEPTED confirmation (``dealStatus``), taken
    from the first affected deal whose own ``status`` is OPENED. An order that only
    reduced or closed an existing position (hedging off), a rejected one, a missing
    confirmation (wait_for_confirm=false, TIMEOUT) or a deal without a status gives None.
    """
    confirmation = result.get("confirmation")
    if not isinstance(confirmation, dict) or confirmation.get("dealStatus") != "ACCEPTED":
        return None
    affected = confirmation.get("affectedDeals")
    if not isinstance(affected, list):
        return None
    for deal in affected:
        if isinstance(deal, dict) and deal.get("status") == "OPENED" and deal.get("dealId"):
            return str(deal["dealId"])
    return None


def short_repr(value: Any, limit: int = 40) -> str:
    """repr(value), cut to ``limit`` characters with an ellipsis."""
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def require_positive_size(size: float) -> None:
    """Refuse locally a size that is not a finite number above zero."""
    if not (math.isfinite(size) and size > 0):
        raise ToolError("INVALID_REQUEST: size must be a positive number.")


def upper_case(value: Any) -> Any:
    """Normalise a string enum input to upper case; anything else is left for validation."""
    return value.strip().upper() if isinstance(value, str) else value
