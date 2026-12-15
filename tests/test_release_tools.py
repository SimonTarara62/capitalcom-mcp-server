"""Offline guards for scripts/release_tools.py (tag check, notes, hashed requirements, sums)."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("release_tools", ROOT / "scripts" / "release_tools.py")
assert _spec and _spec.loader
rt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rt)

CANDIDATE_LINE = (
    "Release candidate 1 of 0.9.2, published to test the release pipeline. Not for production use."
)


def _repo(tmp_path: Path, **versions: str) -> Path:
    """A fake repository root holding the six carriers; keyword overrides pick a carrier's version."""
    v = {
        "pyproject": "0.9.2",
        "init": "0.9.2",
        "server": "0.9.2",
        "package": "0.9.2",
        "manifest": "0.9.2",
        "lock": "0.9.2",
    }
    v.update(versions)
    (tmp_path / "capital_mcp").mkdir()
    (tmp_path / "mcpb").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "capitalcom-mcp"\nversion = "{v["pyproject"]}"\n', encoding="utf-8"
    )
    (tmp_path / "capital_mcp" / "__init__.py").write_text(
        f'"""pkg"""\n\n__version__ = "{v["init"]}"\n', encoding="utf-8"
    )
    (tmp_path / "server.json").write_text(
        json.dumps({"version": v["server"], "packages": [{"version": v["package"]}]}),
        encoding="utf-8",
    )
    (tmp_path / "mcpb" / "manifest.json").write_text(
        json.dumps({"version": v["manifest"]}), encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text(
        'version = 1\n\n[[package]]\nname = "other"\nversion = "9.9.9"\n\n'
        f'[[package]]\nname = "capitalcom-mcp"\nversion = "{v["lock"]}"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_base_version_and_kind():
    assert rt.base_version("0.9.2rc1") == "0.9.2"
    assert rt.base_version("0.9.2") == "0.9.2"
    assert rt.kind("0.9.2") == "final"
    assert rt.kind("0.9.2rc1") == "candidate"
    for bad in ("0.9", "0.9.2.dev1", "v0.9.2"):
        with pytest.raises(ValueError):
            rt.base_version(bad)
        with pytest.raises(ValueError):
            rt.kind(bad)


def test_carriers_reads_all_six(tmp_path):
    assert rt.carriers(_repo(tmp_path)) == {
        "pyproject.toml": "0.9.2",
        "capital_mcp/__init__.py": "0.9.2",
        "server.json": "0.9.2",
        "server.json packages[0]": "0.9.2",
        "mcpb/manifest.json": "0.9.2",
        "uv.lock": "0.9.2",
    }


def test_check_tag_accepts_matching_carriers(tmp_path):
    assert rt.check_tag("v0.9.2", _repo(tmp_path), on_main=True) == "final"


def test_check_tag_names_every_carrier_that_differs(tmp_path):
    root = _repo(tmp_path, init="0.9.1", lock="0.9.3")
    with pytest.raises(ValueError) as err:
        rt.check_tag("v0.9.2", root, on_main=True)
    message = str(err.value)
    assert "capital_mcp/__init__.py" in message and "0.9.1" in message
    assert "uv.lock" in message and "0.9.3" in message
    assert "pyproject.toml" not in message


def test_check_tag_requires_the_v_prefix(tmp_path):
    with pytest.raises(ValueError):
        rt.check_tag("0.9.2", _repo(tmp_path), on_main=True)


def test_final_tag_off_main_is_refused(tmp_path):
    with pytest.raises(ValueError):
        rt.check_tag("v0.9.2", _repo(tmp_path), on_main=False)


def test_candidate_tag_off_main_is_accepted(tmp_path):
    root = _repo(
        tmp_path, pyproject="0.9.2rc1", init="0.9.2rc1", server="0.9.2rc1",
        package="0.9.2rc1", manifest="0.9.2rc1", lock="0.9.2rc1",
    )  # fmt: skip
    assert rt.check_tag("v0.9.2rc1", root, on_main=False) == "candidate"


CHANGELOG = """\
# Changelog

## [Unreleased]

Not for notes.

## [0.9.2] - 2026-12-20

First line.

### Fixed
- Something.

## [0.9.1] - 2026-12-13

Older.
"""


def test_release_notes_returns_the_section_body():
    assert rt.release_notes(CHANGELOG, "0.9.2") == "First line.\n\n### Fixed\n- Something."


def test_candidate_notes_use_the_base_section_and_say_candidate():
    assert rt.release_notes(CHANGELOG, "0.9.2rc1") == (
        CANDIDATE_LINE + "\n\nFirst line.\n\n### Fixed\n- Something."
    )


def test_release_notes_missing_or_empty_section_raises():
    with pytest.raises(ValueError, match="0.9.5"):
        rt.release_notes(CHANGELOG, "0.9.5")
    with pytest.raises(ValueError, match="0.9.3"):
        rt.release_notes("## [Unreleased]\n\n## [0.9.3] - 2026-01-01\n  \n\n## [0.9.2] - x\nA\n", "0.9.3")


def test_requirements_with_project_appends_the_wheel_and_sdist_hashes(tmp_path):
    wheel = tmp_path / "capitalcom_mcp-0.9.2-py3-none-any.whl"
    sdist = tmp_path / "capitalcom_mcp-0.9.2.tar.gz"
    wheel.write_bytes(b"wheel")
    sdist.write_bytes(b"sdist")
    export = "aiofile==3.14.0 \\\n    --hash=sha256:aaaa\n"
    out = rt.requirements_with_project(export, "0.9.2", tmp_path)
    w = hashlib.sha256(b"wheel").hexdigest()
    s = hashlib.sha256(b"sdist").hexdigest()
    assert out == export + f"capitalcom-mcp==0.9.2 \\\n    --hash=sha256:{w} \\\n    --hash=sha256:{s}\n"
    assert out.endswith("\n") and not out.endswith("\n\n")
    sdist.unlink()
    with pytest.raises(ValueError, match="capitalcom_mcp-0.9.2.tar.gz"):
        rt.requirements_with_project(export, "0.9.2", tmp_path)


def test_sha256sums_is_sorted_and_checkable(tmp_path):
    b = tmp_path / "b.txt"
    a = tmp_path / "a.txt"
    b.write_bytes(b"two")
    a.write_bytes(b"one")
    out = rt.sha256sums([b, a])
    lines = out.splitlines()
    assert out.endswith("\n") and len(lines) == 2
    for line, path in zip(lines, (a, b), strict=True):
        digest, name = line.split("  ")
        assert len(digest) == 64 and name == path.name
        assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
