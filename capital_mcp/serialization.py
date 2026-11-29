"""Small JSON serialization helpers for SDK return values."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def _seconds_left(preview: Any, ttl_seconds: int) -> int:
    """Seconds until the preview expires: its own creation time plus the configured TTL."""
    created = getattr(preview, "created_at", None)
    if not isinstance(created, datetime):
        return 0  # unknown age: never over-report
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    age = (datetime.now(UTC) - created).total_seconds()
    return max(0, int(ttl_seconds - age))


def preview_to_dict(preview: Any, ttl_seconds: int = 120) -> dict[str, Any]:
    """Serialize a capital_cli PreviewResult to the MCP tool's response shape.

    ttl_seconds is the server's configured preview lifetime (cap_preview_cache_ttl_s).
    ``suggested_size`` (the nearest valid size after a failed size-increment check) is
    present only when the SDK set it.
    """
    result = {
        "preview_id": preview.preview_id,
        "normalized_request": preview.normalized_request,
        "checks": [c.model_dump() for c in preview.checks],
        "all_checks_passed": preview.all_checks_passed,
        "estimated_entry": preview.estimated_entry,
        "estimated_risk_notes": preview.estimated_risk_notes,
        "expires_in_seconds": _seconds_left(preview, ttl_seconds),
    }
    suggested = getattr(preview, "suggested_size", None)
    if suggested is not None:
        result["suggested_size"] = suggested
    return result
