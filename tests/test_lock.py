"""Offline guard: uv.lock pins every runtime package with hashes; CI bootstrap files are pinned."""

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ROOT_NAME = "capitalcom-mcp"
DEV_TOOLS = {"pytest", "ruff", "mypy", "pip-audit", "twine"}
CI_FILES = [
    "ci/requirements-uv.txt",
    "ci/requirements-build.txt",
    "ci/floor/requirements.txt",
]


def _packages() -> dict[str, dict]:
    data = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {p["name"]: p for p in data["package"]}


def _runtime_tree() -> dict[str, dict]:
    """Packages reached from the root over `dependencies` (markers ignored).

    A dependency that names extras also pulls in that package's optional-dependencies for them.
    """
    packages = _packages()
    seen: dict[str, dict] = {}
    todo = list(packages[ROOT_NAME].get("dependencies", []))
    while todo:
        edge = todo.pop()
        name = edge["name"]
        pkg = packages[name]
        if name not in seen:
            seen[name] = pkg
            todo.extend(pkg.get("dependencies", []))
        for extra in edge.get("extra", []):
            todo.extend(pkg.get("optional-dependencies", {}).get(extra, []))
    return seen


def test_lock_exists_and_names_the_project():
    root = _packages()[ROOT_NAME]
    assert root["source"] == {"editable": "."}


def test_every_runtime_package_is_pinned_with_hashes():
    tree = _runtime_tree()
    assert tree
    for name, pkg in tree.items():
        assert pkg.get("version"), name
        hashes = [w["hash"] for w in pkg.get("wheels", [])]
        assert hashes, name
        assert all(h.startswith("sha256:") for h in hashes), name


def test_no_runtime_package_is_source_only():
    for name, pkg in _runtime_tree().items():
        assert pkg.get("wheels"), name


def test_runtime_tree_excludes_development_tools():
    assert not DEV_TOOLS & set(_runtime_tree())


@pytest.mark.parametrize("rel", CI_FILES)
def test_ci_requirement_files_are_hash_pinned(rel):
    text = (ROOT / rel).read_text(encoding="utf-8").replace("\\\n", " ")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines, rel
    for line in lines:
        assert re.match(r"^[A-Za-z0-9_.\-]+==[^\s;]+(\s*;[^-]*?)?\s+--hash=sha256:[0-9a-f]{64}", line), (
            f"{rel}: {line[:80]}"
        )


def test_uv_pins():
    assert re.search(r"^uv==0\.11\.25\b", (ROOT / "ci/requirements-uv.txt").read_text(), re.M)
    assert re.search(r"^uv==0\.7\.0\b", (ROOT / "ci/floor/requirements.txt").read_text(), re.M)
