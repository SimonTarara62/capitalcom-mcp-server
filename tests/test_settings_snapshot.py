"""Freeze test: the `CAP_*` setting names.

This is a SUPERSET guard, not an exact match (unlike the API-surface snapshot):
a setting may be added, but a name in the snapshot may never be removed or
renamed within a major version. Regenerate (additions only) with
`UPDATE_SNAPSHOT=1 pytest tests/test_settings_snapshot.py` or `make snapshot`.
"""

import json
import os
import pathlib
import re

from capital_mcp.settings_names import all_setting_names

SNAPSHOT = pathlib.Path(__file__).parent / "snapshots" / "settings.json"
PACKAGE = pathlib.Path(__file__).parents[1] / "capital_mcp"


def test_settings_are_a_superset_of_the_snapshot():
    live = set(all_setting_names())
    if os.getenv("UPDATE_SNAPSHOT"):
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        old = set(json.loads(SNAPSHOT.read_text())) if SNAPSHOT.exists() else set()
        SNAPSHOT.write_text(json.dumps(sorted(live | old), indent=2) + "\n")
    assert SNAPSHOT.exists(), "Missing snapshot. Generate it with `make snapshot`."
    removed = sorted(set(json.loads(SNAPSHOT.read_text())) - live)
    assert not removed, (
        f"Setting name(s) removed or renamed: {removed}. Users configure the server with "
        "these names, so removing or renaming one needs a major version. "
        "Restore it (new settings may be added)."
    )


def test_quoted_cap_names_in_the_package_are_listed():
    """A `"CAP_..."` string literal read by the MCP layer must be in the collected list."""
    known = set(all_setting_names())
    found: set[str] = set()
    for path in PACKAGE.glob("*.py"):
        found |= set(re.findall(r'"(CAP_[A-Z_]+)"', path.read_text(encoding="utf-8")))
    assert found <= known, f"CAP_* names used but not collected: {sorted(found - known)}"
