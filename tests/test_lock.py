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
    "ci/floor/uv.pin",
]
UV_PIN = "ci/requirements-uv.txt"
UV_FLOOR = "ci/floor/uv.pin"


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


def _uv_pin(text: str) -> tuple[int, ...]:
    """The version of the one `uv==X.Y.Z` pin in a pin file; every continuation is a hash line."""
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    pins = [ln for ln in lines if not ln.startswith(" ")]
    assert len(pins) == 1, pins
    match = re.fullmatch(r"uv==(\d+)\.(\d+)\.(\d+) \\", pins[0])
    assert match, pins[0]
    hashes = lines[lines.index(pins[0]) + 1 :]
    assert hashes, "no hash lines"
    for n, line in enumerate(hashes):
        tail = "" if n == len(hashes) - 1 else " \\"
        assert re.fullmatch(r"    --hash=sha256:[0-9a-f]{64}" + re.escape(tail), line), line
    return tuple(int(part) for part in match.groups())


def _floor_is_not_above_pin(floor_text: str, pin_text: str) -> bool:
    return _uv_pin(floor_text) <= _uv_pin(pin_text)


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_pipeline_uv_is_one_hashed_pin():
    _uv_pin(_read(UV_PIN))


def test_uv_floor_is_one_hashed_pin_not_above_the_pipeline_uv():
    assert _floor_is_not_above_pin(_read(UV_FLOOR), _read(UV_PIN))


def test_the_floor_rule_compares_versions_and_refuses_a_swapped_pair():
    low = "uv==0.7.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
    high = "uv==0.13.13 \\\n    --hash=sha256:" + "b" * 64 + "\n"
    assert _floor_is_not_above_pin(low, high)  # "0.7.0" > "0.13.13" as strings
    assert not _floor_is_not_above_pin(high, low)


@pytest.mark.parametrize(
    "text",
    [
        "uv==0.13.13\n",  # no hashes
        "uv==0.13.13 \\\n    --hash=sha256:" + "a" * 64 + " \\\n    --index-url x\n",
        "uv>=0.13 \\\n    --hash=sha256:" + "a" * 64 + "\n",
        "uv==0.13.13 \\\n    --hash=sha256:" + "a" * 64 + "\nuv==0.7.0 \\\n    --hash=sha256:"
        + "b" * 64
        + "\n",
    ],
)
def test_the_pin_rule_refuses_a_malformed_pin(text):
    with pytest.raises(AssertionError):
        _uv_pin(text)
