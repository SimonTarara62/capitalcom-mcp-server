"""Offline guard on the shape of the CI end-to-end job (text-level, no YAML dependency)."""

import re
from pathlib import Path

CI = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml").read_text(
    encoding="utf-8"
)


def _e2e_section(text: str) -> str:
    marker = "\n  e2e:\n"
    assert marker in text, "the e2e job header ('  e2e:') was not found in ci.yml"
    rest = text.split(marker, 1)[1]
    nxt = re.search(r"\n  [A-Za-z0-9_-]+:\n", rest)
    return rest[: nxt.start()] if nxt else rest


E2E = _e2e_section(CI)


def test_e2e_never_skips_silently():
    assert "skipping e2e" not in E2E
    assert "exit 0" not in E2E


def test_e2e_checks_all_three_secrets():
    assert "for n in CAP_API_KEY CAP_IDENTIFIER CAP_API_PASSWORD" in E2E
    assert "::error::" in E2E
    assert "exit 1" in E2E


def test_e2e_only_on_canonical_repo():
    assert "github.repository == 'SimonTarara62/capitalcom-mcp-server'" in E2E


def test_e2e_runs_on_the_weekly_schedule():
    assert "github.event_name == 'schedule'" in E2E


def test_e2e_not_triggered_by_pull_requests():
    assert "pull_request" not in E2E


ROOT = Path(__file__).resolve().parents[1]


def test_matrix_matches_classifiers():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    classifiers = re.findall(r'"Programming Language :: Python :: (3\.\d+)"', pyproject)
    m = re.search(r"python-version:\s*\[([^\]]*)\]", CI)
    assert m, "no python-version matrix found in ci.yml"
    matrix = re.findall(r"3\.\d+", m.group(1))
    assert matrix == classifiers == ["3.11", "3.12", "3.13", "3.14"]


def test_setup_python_v7():
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        assert "setup-python@v6" not in wf.read_text(encoding="utf-8"), wf.name


PUBLISH = (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")


def _job(text: str, name: str) -> str:
    marker = f"\n  {name}:\n"
    assert marker in text, f"job '{name}' not found"
    rest = text.split(marker, 1)[1]
    nxt = re.search(r"\n  [A-Za-z0-9_-]+:\n", rest)
    return rest[: nxt.start()] if nxt else rest


def test_both_workflows_pin_the_mcpb_cli():
    for text in (CI, PUBLISH):
        uses = re.findall(r"@anthropic-ai/mcpb@\S+", text)
        assert uses and set(uses) == {"@anthropic-ai/mcpb@2.1.2"}


def test_ci_packs_and_uploads_the_bundle_without_secrets():
    job = _job(CI, "mcpb")
    assert "mcpb@2.1.2 validate mcpb/manifest.json" in job
    assert "mcpb@2.1.2 pack mcpb" in job
    assert "actions/upload-artifact@" in job
    assert "secrets." not in job


def test_publish_uploads_bundle_after_pypi_with_minimal_permissions():
    job = _job(PUBLISH, "release-bundle")
    assert re.search(r"needs:\s*\[publish, pack-bundle\]\s*\n", job)
    assert "contents: write" in job
    assert "id-token" not in job
    # the write-token job runs no npm and no checkout of repository code
    assert "npx" not in job and "checkout" not in job and "npm " not in job
    assert "actions/download-artifact@v8" in job
    assert 'gh release upload "$GITHUB_REF_NAME"' in job
    assert "--clobber" in job and '--repo "$GITHUB_REPOSITORY"' in job
    assert "GH_TOKEN: ${{ github.token }}" in job
    assert "contents: write" not in PUBLISH.replace(job, "")


def test_bundle_is_packed_in_a_read_only_job():
    job = _job(PUBLISH, "pack-bundle")
    assert "contents: read" in job and "write" not in job
    assert "persist-credentials: false" in job
    assert "mcpb@2.1.2 validate mcpb/manifest.json" in job
    assert "mcpb@2.1.2 pack mcpb" in job
    assert "removeprefix" in job and "manifest.json" in job  # tag must equal the manifest version
    assert "actions/upload-artifact@v7" in job
    assert "gh " not in job and "GH_TOKEN" not in job


def test_ci_bundle_job_is_read_only():
    job = _job(CI, "mcpb")
    assert "contents: read" in job and "persist-credentials: false" in job


def test_publish_job_keeps_trusted_publishing_scope():
    job = _job(PUBLISH, "publish")
    assert "environment:\n      name: pypi" in job
    scopes = re.findall(r"^\s+([a-z-]+): (?:write|read)\b", job, re.MULTILINE)
    assert scopes == ["id-token"], scopes


def test_no_third_party_actions_added():
    allowed = ("actions/", "pypa/")
    for text in (CI, PUBLISH):
        for ref in re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", text, re.MULTILINE):
            assert ref.startswith(allowed), f"unexpected action {ref}"


def test_every_workflow_declares_read_only_workflow_permissions():
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text(encoding="utf-8")
        block = re.search(r"^permissions:\n((?:[ \t]+\S.*\n|[ \t]*\n)+)", text, re.MULTILINE)
        assert block, f"{wf.name}: no workflow-level permissions block"
        assert not re.search(r":\s*write\b", block.group(1)), f"{wf.name}: write at workflow level"
        assert re.search(r"^\s+contents:\s*read\b", block.group(1), re.MULTILINE), wf.name
