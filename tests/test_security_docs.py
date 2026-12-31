"""The public documents say what the release does, and the release workflow runs what they say."""

import re
import sys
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
    r"^(?:if )?"
    r"((?:uvx )?(?:gh attestation verify|gh release verify-asset|gh release verify"
    r"|pypi-attestations verify pypi|sha256sum --check)\b.*)$"
)


def _commands(text: str, *, workflow: bool, gh_repo: str = "") -> list[str]:
    """Every verification command in ``text``, one normalised string each.

    Backslash continuations are joined, white space is collapsed and quotes are dropped (shell
    syntax). The document is compared as written. For the workflow, its variables become the
    values the document writes (``$REPO``, ``$TAG``). Two things the
    job does implicitly are made explicit the way the document writes them: ``GH_REPO`` in the
    job's environment becomes ``--repo <repository>`` on the two ``gh release`` commands, and the
    job's ``pypi-attestations`` (from the project's environment) is the document's ``uvx
    pypi-attestations``.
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
            if command.startswith("gh release") and gh_repo:
                command += f" --repo {gh_repo}"
            if command.startswith("pypi-attestations"):
                command = "uvx " + command
        found.append(command)
    return sorted(found)


def _job() -> tuple[str, str]:
    """The verify job's shell text, and the repository its environment gives ``gh``."""
    job = load("publish.yml")["jobs"]["verify"]
    assert job["env"]["GH_REPO"] == "${{ github.repository }}"
    return run_text(job), REPO


def _differences(job_run: str, section: str) -> set[str]:
    job = _commands(job_run, workflow=True, gh_repo=REPO)
    doc = _commands(section, workflow=False)
    return {c for c in job if c not in doc} | {c for c in doc if c not in job}


def test_documented_commands_are_the_ones_the_release_runs():
    run, _ = _job()
    section = _verifying()
    commands = _commands(run, workflow=True, gh_repo=REPO)
    # Six invocations: two attestation checks, the release, its bundle, PyPI, the sums.
    assert len(commands) == 6, commands
    assert any(c.startswith("gh release verify ") for c in commands)
    assert any(c.startswith("gh release verify-asset ") for c in commands)
    assert _differences(run, section) == set()
    # The macOS form of the checksum command is the one documented difference.
    assert "shasum -a 256 -c SHA256SUMS" in section
    assert "sha256sum --check SHA256SUMS" in section


def test_pypi_check_compares_the_release_file_itself():
    # A local path makes pypi-attestations check PyPI's attestation against this file's own
    # digest; "pypi:<name>" would only show that PyPI's copy is attested.
    run, _ = _job()
    for text in (run, _verifying()):
        pypi = [c for c in _commands(text, workflow=False) if "pypi-attestations" in c]
        assert len(pypi) == 1, pypi
        assert pypi[0].endswith(" $file"), pypi[0]
        assert "pypi:" not in pypi[0]


def test_the_comparison_notices_a_changed_command():
    run, _ = _job()
    section = _verifying()
    release_repo = f" --repo {REPO}"
    drifted = [
        section.replace("--source-ref refs/tags/vX.Y.Z", "--source-ref refs/heads/main"),
        section.replace(f"--repo {REPO} \\", "\\", 1),
        section.replace("--predicate-type https://cyclonedx.org/bom", ""),
        section.replace("gh release verify-asset", "gh release verify"),
        section.replace("--signer-workflow", "--signer-repo"),
        section.replace("pypi-attestations verify pypi", "pypi-attestations verify github"),
        # The release commands need --repo: the user's folder is not a clone.
        section.replace(f"gh release verify vX.Y.Z{release_repo}", "gh release verify vX.Y.Z"),
        section.replace(f"mcpb{release_repo}", "mcpb"),
        # Every other normalisation: the thing it hides must still show when it changes.
        section.replace("publish.yml", "other.yml", 1),  # $REPO in the signer workflow
        section.replace("gh release verify vX.Y.Z", "gh release verify vX.Y.W"),  # $TAG
        section.replace('    "$file"\ndone', '    "pypi:${file#./}"\ndone'),  # the file checked
        section.replace("uvx pypi-attestations", "pypi-attestations"),  # the uvx prefix
        section.replace('"$file" --repo', '"$other" --repo', 1),  # a quoted argument
        section.replace("    --signer-workflow", "    --signer-x", 1),  # a continuation line
        section.replace("sha256sum --check SHA256SUMS", "sha256sum --check SUMS"),
    ]
    for text in drifted:
        assert text != section
        assert _differences(run, text), text
    assert _differences(run.replace("--source-ref", "--source-digest"), section)
    assert _differences(run.replace("--predicate-type", "--predicate"), section)
    assert _differences(
        run.replace('gh release verify "$TAG"', 'gh release verify "$REPO"'), section
    )


def test_uv_floor_is_only_claimed_from_0_9_2():
    # The 0.9.1 bundle has no uv floor, so every paragraph that names the floor names 0.9.2.
    for name in ("README.md", "wiki/Bundle-Settings.md", "wiki/Troubleshooting-FAQ.md"):
        for paragraph in re.split(r"\n\s*\n", _read(name)):
            if "0.7.0" in paragraph:
                assert "0.9.2" in paragraph, (name, paragraph)


# Sentences that mention provenance or attestation and a release, and make no claim about which
# files are covered. Each was read; the reason is beside it.
ALLOWED_PROVENANCE_SENTENCES = (
    "## Release provenance",  # a heading
    "a signed SBOM, which lists what the lock pins",  # names the wheel and the bundle
    "PyPI attaches its own attestation to the wheel and the source distribution",  # names both
    # Claims provenance for the bundle alone, which is one of the six; "release" is only link text.
    "so it installs exactly the tested versions, and it has signed provenance",
    "PyPI may need a moment to show the attestation of a new release",  # timing only
)


def _unqualified_provenance_sentences(name: str) -> list[str]:
    bad = []
    text = _read(name)
    if name == "CHANGELOG.md":  # older entries are history, not claims about this release flow
        text = text.split("\n## [0.", 1)[0]
    flat = " ".join(text.split())
    for sentence in re.split(r"(?<=[.])\s+(?=[A-Za-z*`\[#])|\s(?=## )|\s(?=- )", flat):
        lower = sentence.lower()
        if not (("provenance" in lower or "attest" in lower) and "release" in lower):
            continue
        names_files = "SHA256SUMS" in sentence or all(
            n in lower for n in ("requirements.txt", "sbom", "api_surface.json")
        )
        if not names_files and not any(a in sentence for a in ALLOWED_PROVENANCE_SENTENCES):
            bad.append(sentence)
    return bad


def test_every_provenance_claim_names_the_files_it_covers():
    # Only the six files in SHA256SUMS are attested; SHA256SUMS and the bundles are not, so a
    # phrase such as "every release file" or "the other files of a release" is not accepted.
    for name in ("SECURITY.md", "README.md", "CHANGELOG.md"):
        assert _unqualified_provenance_sentences(name) == [], name


def test_the_provenance_rule_catches_the_overstated_sentence(tmp_path, monkeypatch):
    quoted = (
        "From 0.9.2, the wheel, the source distribution, the bundle and the other files of a "
        "release carry signed provenance that you can check yourself: see x."
    )
    monkeypatch.setattr(sys.modules[__name__], "_read", lambda name: quoted)
    assert _unqualified_provenance_sentences("README.md") == [quoted]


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
    floor = re.search(r"^uv==([0-9.]+)", _read("ci/floor/uv.pin"), re.M)
    assert floor
    phrase = f"`uv` {floor.group(1)} or newer"
    for name in ("wiki/Bundle-Settings.md", "wiki/Troubleshooting-FAQ.md", "README.md"):
        assert phrase in _read(name), name


def test_releasing_describes_the_tag_flow():
    text = _read("RELEASING.md")
    for needle in ("git push origin vX.Y.Z", "Approve", "rc"):
        assert needle in text, needle
    assert "Publish a GitHub Release" not in text


def test_releasing_opens_a_pull_request_before_it_waits_for_ci():
    # ci.yml runs on pull requests and on pushes to main: a pushed release branch starts no CI.
    text = _read("RELEASING.md")
    candidate = text[text.index("## The release candidate"):text.index("## Release\n")]
    waits = candidate.index("wait for CI")
    assert "draft pull request" in candidate[:waits]


def test_readme_carries_the_verifymcp_badge_and_its_limits():
    readme = _read("README.md")
    badge = (
        "[![VerifyMCP score]"
        "(https://verifymcp.io/badge/simontarara62-capitalcom-mcp-server/capitalcom-mcp.svg)]"
        "(https://verifymcp.io/servers/simontarara62-capitalcom-mcp-server/capitalcom-mcp)"
    )
    assert badge in readme
    assert (
        "\nVerifyMCP score: automated third-party scan of the published package; "
        "not a security audit or an endorsement.\n"
    ) in readme


def _base_version() -> str:
    """The version in pyproject.toml without an ``rcN`` suffix."""
    match = re.search(r'^version = "([^"]+)"', _read("pyproject.toml"), re.M)
    assert match, "no version in pyproject.toml"
    return re.sub(r"rc\d+$", "", match.group(1))


def _current_notes(changelog: str, base_version: str) -> str:
    """``[Unreleased]`` when it has entries, otherwise the section of ``base_version``.

    The release step moves the entries under ``## [x.y.z] - <date>`` and leaves
    ``[Unreleased]`` empty, so on the release branch the notes are in the version's section.
    """
    unreleased = _section(changelog, "[Unreleased]")
    if unreleased.strip():
        return unreleased
    match = re.search(
        rf"^## \[{re.escape(base_version)}\][^\n]*\n(.*?)(?=^## |\Z)", changelog, re.M | re.S
    )
    assert match, f"no section [{base_version}]"
    return match.group(1)


_NOTES = "### Fixed\n- Requires `capitalcom-cli` 0.8.2.\n"


def test_current_notes_are_the_unreleased_section_when_it_has_entries():
    changelog = f"# Changelog\n\n## [Unreleased]\n\n{_NOTES}\n## [0.9.2] - 2026-12-15\n\nold\n"
    assert _current_notes(changelog, "0.9.2").strip() == _NOTES.strip()


def test_current_notes_are_the_version_section_after_the_release_step():
    changelog = (
        f"# Changelog\n\n## [Unreleased]\n\n## [0.9.3] - 2026-12-20\n\n{_NOTES}\n"
        "## [0.9.2] - 2026-12-15\n\nold\n"
    )
    assert _current_notes(changelog, "0.9.3").strip() == _NOTES.strip()


def test_unreleased_changelog_names_the_sdk_it_requires():
    section = _current_notes(_read("CHANGELOG.md"), _base_version())
    assert "capitalcom-cli` 0.8.3" in section
    assert "fastmcp` 4.2.9" in section
    assert "### Fixed" in section
    assert "FASTMCP_HTTP_ALLOWED_HOSTS" in section
