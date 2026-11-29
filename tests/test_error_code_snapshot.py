"""Freeze test: the error codes a client can receive.

This is a SUPERSET guard, not an exact match (unlike the API-surface snapshot):
a new code may be added freely, but a code in the snapshot may never be renamed
or removed within a major version. Regenerate (additions only) with
`UPDATE_SNAPSHOT=1 pytest tests/test_error_code_snapshot.py` or `make snapshot`.
"""

import json
import os
import pathlib
import re

from capital_mcp.error_codes import all_error_codes

SNAPSHOT = pathlib.Path(__file__).parent / "snapshots" / "error_codes.json"
PACKAGE = pathlib.Path(__file__).parents[1] / "capital_mcp"


def test_error_codes_are_a_superset_of_the_snapshot():
    live = set(all_error_codes())
    if os.getenv("UPDATE_SNAPSHOT"):
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        old = set(json.loads(SNAPSHOT.read_text())) if SNAPSHOT.exists() else set()
        SNAPSHOT.write_text(json.dumps(sorted(live | old), indent=2) + "\n")
    assert SNAPSHOT.exists(), "Missing snapshot. Generate it with `make snapshot`."
    frozen = set(json.loads(SNAPSHOT.read_text()))
    removed = sorted(frozen - live)
    assert not removed, (
        f"Error code(s) removed or renamed: {removed}. Clients match on these codes, "
        "so removing or renaming one needs a major version. Restore it (new codes may be added)."
    )


def test_snapshot_has_the_sdk_0_8_codes():
    frozen = set(json.loads(SNAPSHOT.read_text()))
    assert {"PREVIEW_ACCOUNT_MISMATCH", "STREAMING_DISABLED"} <= frozen


def test_server_literal_codes_are_listed():
    """Any code the server writes as a literal must be in the collected list."""
    known = set(all_error_codes())
    found: set[str] = set()
    for path in PACKAGE.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        found |= set(re.findall(r'"code":\s*"([A-Z][A-Z_]+)"', text))
        found |= set(re.findall(r'"(INVALID_[A-Z_]+):', text))
    assert found <= known, f"codes produced by the server but not collected: {sorted(found - known)}"
