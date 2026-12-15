#!/usr/bin/env python3
"""Stage the Claude Desktop install bundle from the root lock.

The bundle carries the server's source and a ``uv.lock`` that is generated here, from the
runtime pins of the root ``uv.lock``, and proven to be a subset of it. Nothing is resolved
at install. Standard library only; the only subprocesses are ``uv export`` and ``uv lock``.

    python3 scripts/build_bundle.py --out build/bundle
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_PACKAGE = "capitalcom-mcp"
BUNDLE_PACKAGE = "capitalcom-mcp-bundle"
EXPORT_COMMAND = [
    "uv",
    "export",
    "--frozen",
    "--no-emit-project",
    "--no-header",
    "--no-annotate",
    "--format",
    "requirements.txt",
]
BUNDLE_FILES = ("manifest.json", "server.py", "README.md", ".mcpbignore")
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*==[^\s;\\]+)")
# Written into every staging directory; only a directory that holds it is ever replaced.
# mcpb/.mcpbignore keeps it out of the packed bundle.
STAGING_MARKER = ".staged-by-build-bundle"


class StagingRefused(Exception):
    """``--out`` names something this script did not stage, so it is left alone."""


def runtime_pins(export_text: str) -> list[str]:
    """``name==version`` for every entry of a ``uv export``; hashes, markers, comments dropped."""
    pins: list[str] = []
    for line in export_text.splitlines():
        match = PIN.match(line)
        if match and match.group(1) not in pins:
            pins.append(match.group(1))
    return pins


def _toml_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_array(values: list[str]) -> str:
    if not values:
        return "[]"
    return "[\n" + "".join(f"    {_toml_string(v)},\n" for v in values) + "]"


def bundle_pyproject(root_pyproject_text: str, pins: list[str]) -> str:
    """The bundle's own project: the root's dependencies, never installed as a package."""
    project = tomllib.loads(root_pyproject_text)["project"]
    return (
        "[project]\n"
        f"name = {_toml_string(BUNDLE_PACKAGE)}\n"
        'version = "0.0.0"\n'
        'description = "Install bundle for the unofficial Capital.com MCP server (not published)"\n'
        f"requires-python = {_toml_string(project['requires-python'])}\n"
        f"dependencies = {_toml_array(project['dependencies'])}\n"
        "\n"
        "[tool.uv]\n"
        "package = false\n"
        f"constraint-dependencies = {_toml_array(pins)}\n"
    )


def _clear(out: Path) -> None:
    """Remove ``out`` if this script staged it; leave anything else alone and refuse."""
    if not out.exists() and not out.is_symlink():
        return
    if out.is_dir() and not out.is_symlink():
        if not any(out.iterdir()):
            return
        if (out / STAGING_MARKER).is_file():
            shutil.rmtree(out)
            return
    raise StagingRefused(
        f"{out} is not a staging directory made by this script (no {STAGING_MARKER} in it); "
        "it was left as it is. Choose another --out, or remove it yourself."
    )


def stage_files(root: Path, out: Path, pins: list[str]) -> None:
    """Lay the bundle out in ``out``. No network, no subprocess.

    ``out`` may be missing, empty, or a directory this script staged earlier (it is replaced);
    anything else raises ``StagingRefused`` and is not touched.
    """
    _clear(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / STAGING_MARKER).write_text(
        "Staged by scripts/build_bundle.py; replaced on the next run.\n", encoding="utf-8"
    )
    for name in BUNDLE_FILES:
        shutil.copy2(root / "mcpb" / name, out / name)
    shutil.copytree(
        root / "capital_mcp",
        out / "capital_mcp",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    (out / "pyproject.toml").write_text(bundle_pyproject(pyproject, pins), encoding="utf-8")


def lock_table(lock_text: str) -> dict[tuple[str, str], set[str]]:
    """Every package of a ``uv.lock`` as (name, version) -> its wheel and sdist hashes."""
    table: dict[tuple[str, str], set[str]] = {}
    for package in tomllib.loads(lock_text).get("package", []):
        hashes = {wheel["hash"] for wheel in package.get("wheels", []) if "hash" in wheel}
        sdist = package.get("sdist", {})
        if "hash" in sdist:
            hashes.add(sdist["hash"])
        table[(package["name"], package.get("version", ""))] = hashes
    return table


def check_subset(stage_lock_text: str, root_lock_text: str) -> list[str]:
    """Problems that stop the staged lock from being a subset of the root lock; [] is a pass."""
    stage, root = lock_table(stage_lock_text), lock_table(root_lock_text)
    problems: list[str] = []
    for (name, version), hashes in sorted(stage.items()):
        if name == BUNDLE_PACKAGE:
            continue
        if name == SERVER_PACKAGE:
            problems.append(f"{name} {version} is in the bundle lock: the server must ship as source")
            continue
        known = root.get((name, version))
        if known is None:
            problems.append(f"{name} {version} is not in the root lock")
            continue
        for extra in sorted(hashes - known):
            problems.append(f"{name} {version}: hash {extra} is not in the root lock")
    return problems


def _export() -> str:
    return subprocess.run(
        EXPORT_COMMAND, cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage the install bundle from the root lock.")
    parser.add_argument("--out", type=Path, required=True, help="directory to stage into")
    out = parser.parse_args(argv).out.resolve()

    pins = runtime_pins(_export())
    try:
        stage_files(ROOT, out, pins)
    except StagingRefused as refused:
        print(f"build_bundle: {refused}", file=sys.stderr)
        return 2
    subprocess.run(["uv", "lock"], cwd=out, check=True)

    problems = check_subset(
        (out / "uv.lock").read_text(encoding="utf-8"),
        (ROOT / "uv.lock").read_text(encoding="utf-8"),
    )
    for problem in problems:
        print(f"bundle lock: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"bundle staged in {out}: {len(pins)} pinned packages, lock is a subset of uv.lock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
