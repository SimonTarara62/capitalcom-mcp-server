"""Pure helpers that shrink broker responses into compact, token-cheap shapes."""

from __future__ import annotations

from typing import Any

_PRICE_COLUMNS = ["t", "o", "h", "l", "c", "v"]


def _mid(side: Any) -> float | None:
    """Mid of a {bid, ask} dict; the single present side if one is missing."""
    if not isinstance(side, dict):
        return None
    values = [float(x) for x in (side.get("bid"), side.get("ask")) if x is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 5)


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
