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
    """The position id of an executed market order: confirmation.affectedDeals[0].dealId.

    ``confirmation.dealId`` is the ORDER id, which cap_trade_positions_get does not
    accept. None when there is no confirmation (wait_for_confirm=false, TIMEOUT) or it
    names no affected deal.
    """
    confirmation = result.get("confirmation")
    if not isinstance(confirmation, dict):
        return None
    affected = confirmation.get("affectedDeals")
    if not isinstance(affected, list) or not affected or not isinstance(affected[0], dict):
        return None
    deal_id = affected[0].get("dealId")
    return str(deal_id) if deal_id else None


def upper_case(value: Any) -> Any:
    """Normalise a string enum input to upper case; anything else is left for validation."""
    return value.strip().upper() if isinstance(value, str) else value
