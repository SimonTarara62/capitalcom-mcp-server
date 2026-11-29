"""Pure helpers that shrink broker responses into compact, token-cheap shapes."""

from __future__ import annotations

import math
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
