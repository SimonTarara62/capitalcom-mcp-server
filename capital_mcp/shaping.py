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
