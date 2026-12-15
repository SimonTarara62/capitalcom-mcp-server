"""The public documents say what the release does, and the release workflow runs what they say."""

import re
from pathlib import Path

from tests._workflows import load, run_text

ROOT = Path(__file__).resolve().parents[1]

COMMAND_FAMILIES = (
    "gh attestation verify",
    "--signer-workflow",
    "--source-ref",
    "--predicate-type https://cyclonedx.org/bom",
    "gh release verify",
    "gh release verify-asset",
    "pypi-attestations verify pypi",
    "SHA256SUMS",
)


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """The body of a ``## heading`` section, up to the next ``## `` heading."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no section {heading!r}"
    return match.group(1)


def _verifying() -> str:
    return _section(_read("SECURITY.md"), "Verifying a release")


def test_security_policy_has_a_verifying_section_with_every_command():
    section = _verifying()
    for needle in (*COMMAND_FAMILIES, "api_surface.json", "from 0.9.2", "GitHub CLI 2.81.0"):
        assert needle in section, needle


def test_verifying_section_states_the_limits():
    section = _verifying()
    assert "does not show that the code is safe" in section
    assert "No independent security audit" in section
    assert re.search(r"title and notes[^.]*(editable|can still be edited)", section)


def test_documented_commands_are_the_ones_the_release_runs():
    job = load("publish.yml")["jobs"]["verify"]
    run = run_text(job)
    for needle in COMMAND_FAMILIES:
        assert needle in run, needle
    section = _verifying()
    for needle in COMMAND_FAMILIES:
        assert needle in section, needle
    # The repository and the signer workflow in the documented commands are the ones checked.
    assert "SimonTarara62/capitalcom-mcp-server/.github/workflows/publish.yml" in section
    assert "https://github.com/SimonTarara62/capitalcom-mcp-server" in section


def test_readme_links_the_verifying_section_from_install_and_pinning():
    readme = _read("README.md")
    for heading in ("Install", "Claude Desktop bundle", "Pinning for production / real-money use"):
        match = re.search(
            rf"^#{{2,3}} {re.escape(heading)}\n(.*?)(?=^#{{2,3}} )", readme, re.M | re.S
        )
        assert match, heading
        assert "SECURITY.md#verifying-a-release" in match.group(1), heading


def test_readme_hash_install_names_only_commands_that_check_hashes():
    match = re.search(
        r"^### Pinning for production / real-money use\n(.*?)(?=^## )",
        _read("README.md"),
        re.M | re.S,
    )
    assert match
    pinning = match.group(1)
    assert "--require-hashes" in pinning
    assert "--constraints" not in pinning


def test_uv_floor_is_documented():
    floor = re.search(r"^uv==([0-9.]+)", _read("ci/floor/requirements.txt"), re.M)
    assert floor
    phrase = f"`uv` {floor.group(1)} or newer"
    for name in ("wiki/Bundle-Settings.md", "wiki/Troubleshooting-FAQ.md", "README.md"):
        assert phrase in _read(name), name


def test_releasing_describes_the_tag_flow():
    text = _read("RELEASING.md")
    for needle in ("git push origin vX.Y.Z", "Approve", "rc"):
        assert needle in text, needle
    assert "Publish a GitHub Release" not in text
