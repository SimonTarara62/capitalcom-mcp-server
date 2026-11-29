"""Freeze test: the command-line surface of `capitalcom-mcp`.

This is a SUPERSET guard, not an exact match (unlike the API-surface snapshot):
subcommands, options and choices may be added, but everything in the snapshot
must still exist. Regenerate (additions only) with
`UPDATE_SNAPSHOT=1 pytest tests/test_cli_surface_snapshot.py` or `make snapshot`.
"""

import argparse
import json
import os
import pathlib

from capital_mcp.cli import build_parser

SNAPSHOT = pathlib.Path(__file__).parent / "snapshots" / "cli_surface.json"
EMPTY: dict = {"options": [], "choices": {}}


def _options(parser: argparse.ArgumentParser) -> dict:
    flat = [a for a in parser._actions if not isinstance(a, argparse._SubParsersAction)]
    return {
        "options": sorted(o for a in flat for o in a.option_strings),
        "choices": {
            a.option_strings[-1]: sorted(a.choices) for a in flat if a.option_strings and a.choices
        },
    }


def build_surface() -> dict:
    parser = build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return {
        "top_level": _options(parser),
        "subcommands": {name: _options(p) for name, p in sorted(sub.choices.items())},
    }


def _missing(frozen: dict, live: dict) -> list[str]:
    out: list[str] = []
    scopes = [("top_level", frozen["top_level"], live["top_level"])]
    for name, f in frozen["subcommands"].items():
        if name not in live["subcommands"]:
            out.append(f"subcommand {name}")
        scopes.append((name, f, live["subcommands"].get(name, EMPTY)))
    for scope, f, cur in scopes:
        out += [f"{scope} {o}" for o in f["options"] if o not in cur["options"]]
        for opt, vals in f["choices"].items():
            out += [f"{scope} {opt}={v}" for v in vals if v not in cur["choices"].get(opt, [])]
    return out


def _union(x: dict, y: dict) -> dict:
    return {
        "options": sorted(set(x["options"]) | set(y["options"])),
        "choices": {
            k: sorted(set(x["choices"].get(k, [])) | set(y["choices"].get(k, [])))
            for k in sorted(set(x["choices"]) | set(y["choices"]))
        },
    }


def _merge(a: dict, b: dict) -> dict:
    names = sorted(set(a["subcommands"]) | set(b["subcommands"]))
    return {
        "top_level": _union(a["top_level"], b["top_level"]),
        "subcommands": {
            n: _union(a["subcommands"].get(n, EMPTY), b["subcommands"].get(n, EMPTY))
            for n in names
        },
    }


def test_cli_surface_is_a_superset_of_the_snapshot():
    live = build_surface()
    if os.getenv("UPDATE_SNAPSHOT"):
        base = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else live
        SNAPSHOT.write_text(json.dumps(_merge(base, live), indent=2, sort_keys=True) + "\n")
    assert SNAPSHOT.exists(), "Missing snapshot. Generate it with `make snapshot`."
    missing = _missing(json.loads(SNAPSHOT.read_text()), live)
    assert not missing, (
        f"CLI surface lost: {missing}. Removing or renaming a subcommand, option or "
        "choice needs a major version. Restore it (new ones may be added)."
    )
