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


REPO = "SimonTarara62/capitalcom-mcp-server"
COMMAND_START = re.compile(
    r"^(?:if )?(?:uvx )?"
    r"((?:gh attestation verify|gh release verify-asset|gh release verify"
    r"|pypi-attestations verify pypi|sha256sum --check)\b.*)$"
)


def _commands(text: str, *, workflow: bool) -> list[str]:
    """Every verification command in ``text``, one normalised string each.

    Backslash continuations are joined, white space is collapsed and quotes are dropped. For the
    workflow, its variables become the values the document writes. Two differences are deliberate
    and are encoded here: the job relies on ``GH_REPO`` where the document passes ``--repo``
    (removed from the two ``gh release`` commands), and the job's ``$name`` is the document's
    ``${file#./}``.
    """
    joined = re.sub(r"\\\n\s*", " ", text)
    found = []
    for line in joined.splitlines():
        match = COMMAND_START.match(" ".join(line.split()))
        if not match:
            continue
        command = match.group(1).removesuffix("; then").replace('"', "")
        if workflow:
            command = command.replace("$REPO", REPO).replace("$TAG", "vX.Y.Z")
            command = command.replace("pypi:$name", "pypi:${file#./}")
        else:
            command = command.replace(f" --repo {REPO}", "") if "gh release" in command else command
        found.append(command)
    return sorted(found)


def _differences(job_run: str, section: str) -> set[str]:
    job, doc = _commands(job_run, workflow=True), _commands(section, workflow=False)
    return {c for c in job if c not in doc} | {c for c in doc if c not in job}


def test_documented_commands_are_the_ones_the_release_runs():
    run = run_text(load("publish.yml")["jobs"]["verify"])
    section = _verifying()
    commands = _commands(run, workflow=True)
    # Six invocations: two attestation checks, the release, its bundle, PyPI, the sums.
    assert len(commands) == 6, commands
    assert any(c.startswith("gh release verify ") for c in commands)
    assert any(c.startswith("gh release verify-asset ") for c in commands)
    assert _differences(run, section) == set()
    # The macOS form of the checksum command is the one documented difference.
    assert "shasum -a 256 -c SHA256SUMS" in section
    assert "sha256sum --check SHA256SUMS" in section


def test_the_comparison_notices_a_changed_command():
    run = run_text(load("publish.yml")["jobs"]["verify"])
    section = _verifying()
    drifted = [
        section.replace("--source-ref refs/tags/vX.Y.Z", "--source-ref refs/heads/main"),
        section.replace(f"--repo {REPO} \\", "\\", 1),
        section.replace("--predicate-type https://cyclonedx.org/bom", ""),
        section.replace("gh release verify-asset", "gh release verify"),
        section.replace("--signer-workflow", "--signer-repo"),
        section.replace("pypi-attestations verify pypi", "pypi-attestations verify github"),
    ]
    for text in drifted:
        assert text != section
        assert _differences(run, text), text
    assert _differences(run.replace("--source-ref", "--source-digest"), section)
    assert _differences(run.replace("--predicate-type", "--predicate"), section)


def test_uv_floor_is_only_claimed_from_0_9_2():
    # The 0.9.1 bundle has no uv floor, so every paragraph that names the floor names 0.9.2.
    for name in ("README.md", "wiki/Bundle-Settings.md", "wiki/Troubleshooting-FAQ.md"):
        for paragraph in re.split(r"\n\s*\n", _read(name)):
            if "0.7.0" in paragraph:
                assert "0.9.2" in paragraph, (name, paragraph)


def test_no_public_file_says_every_release_file_is_signed():
    # Only the six files in SHA256SUMS are attested; SHA256SUMS and the bundles are not.
    for name in ("SECURITY.md", "README.md", "CHANGELOG.md"):
        assert "every release file" not in _read(name).lower(), name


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
