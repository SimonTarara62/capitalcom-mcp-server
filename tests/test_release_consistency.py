"""Offline guard: every place that states the package version agrees."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

import capital_mcp

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("release_tools", ROOT / "scripts" / "release_tools.py")
assert _spec and _spec.loader
release_tools = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_tools)


def _pyproject_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
    assert match, "no version in pyproject.toml"
    return match.group(1)


def test_package_version_matches_pyproject():
    assert capital_mcp.__version__ == _pyproject_version()


def test_server_json_versions_match():
    data = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    version = _pyproject_version()
    assert data["version"] == version
    assert [p["version"] for p in data["packages"]] == [version] * len(data["packages"])


def test_pinned_examples_match():
    version = _pyproject_version()
    files = [ROOT / "README.md", *sorted((ROOT / "wiki").glob("*.md"))]
    stale = {
        f"{path.relative_to(ROOT)}: {pin}"
        for path in files
        for pin in re.findall(
            r"capitalcom-mcp==([0-9][0-9A-Za-z.]*)", path.read_text(encoding="utf-8")
        )
        if pin.rstrip(".") != version
    }
    assert not stale, f"pinned examples not at {version}: {sorted(stale)}"


def test_changelog_has_section_for_current_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{release_tools.base_version(_pyproject_version())}] - " in changelog


def test_no_public_file_claims_previews_are_reusable():
    files = [ROOT / "README.md", ROOT / "SECURITY.md", *sorted((ROOT / "wiki").glob("*.md"))]
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "Known limitation" not in text, path.name
        assert "executed more than once" not in text, path.name
    for name, needle in [
        ("README.md", "CAP_PREVIEW_REUSE"),
        ("wiki/Safety-Model.md", "CAP_PREVIEW_REUSE"),
        ("wiki/Configuration-Reference.md", "CAP_PREVIEW_REUSE"),
        ("wiki/Error-Reference.md", "PREVIEW_ALREADY_USED"),
    ]:
        assert needle in (ROOT / name).read_text(encoding="utf-8"), f"{name}: {needle}"


def test_preview_docs_cover_rejected_and_stream_errors():
    for name in ("wiki/Safety-Model.md", "README.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "REJECTED" in text, name
    assert "cap_stream_" in (ROOT / "wiki/Error-Reference.md").read_text(encoding="utf-8")


def test_config_page_says_ask_behaves_like_block():
    text = (ROOT / "wiki/Configuration-Reference.md").read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| `CAP_PREVIEW_REUSE`"))
    assert "`ask` behaves like `block`" in row


def test_install_links_match_current_version():
    from capital_mcp import client_setup

    version = _pyproject_version()
    expected = {
        "cursor": client_setup.cursor_link(client_setup.server_entry("cursor", version=version)),
        "vscode": client_setup.vscode_link(
            client_setup.server_entry("vscode", version=version), web=True
        ),
    }
    for path in (ROOT / "README.md", ROOT / "wiki" / "Client-Setup.md"):
        text = path.read_text(encoding="utf-8")
        found = {
            "cursor": set(re.findall(r"cursor://[^\s)]+", text)),
            "vscode": set(re.findall(r"https://vscode\.dev/redirect\?[^\s)]+", text)),
        }
        for client, link in expected.items():
            assert found[client] == {link}, (
                f"{path.name}: {client} install link is missing or stale for {version}; "
                f"run `capitalcom-mcp setup --client {client} --link` and paste the result"
            )


def test_no_sdk_verification_marker_is_left_in_tracked_files():
    """Lines marked for a check against the released SDK had to be verified; none may remain."""
    import subprocess

    listing = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=False)
    if listing.returncode != 0:
        pytest.skip("not a checkout")
    marker = "SDK-" + "0.8"  # built here so this file does not contain the literal
    left = []
    for name in listing.stdout.decode().split("\0"):
        path = ROOT / name
        if not name or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if marker in text:
            left.append(name)
    assert not left, f"unverified SDK markers left in: {left}"


def test_mcpb_bundle_versions_match():
    version = _pyproject_version()
    manifest = json.loads((ROOT / "mcpb" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == version


def test_lock_root_version_matches():
    import tomllib

    data = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    root = next(p for p in data["package"] if p["name"] == "capitalcom-mcp")
    assert root["version"] == _pyproject_version()
