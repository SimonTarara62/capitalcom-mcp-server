"""Offline guards on the release workflow (publish.yml): trigger, job order, rights, commands.

The workflow cannot run before a tag is pushed, so these checks are its only test here. The
draft-release step guards an irreversible path, so its shell body is also run against a stub
``gh`` (see the end of this file).
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._workflows import load, run_text, write_scopes

WF = load("publish.yml")
JOBS = WF["jobs"]
REPO_WORKFLOW = "/.github/workflows/publish.yml"


def _uses(job: dict, action: str) -> list[dict]:
    return [s for s in job.get("steps", []) if s.get("uses", "").startswith(f"{action}@")]


def test_publish_triggers_only_on_version_tags():
    assert WF["name"] == "Release"
    assert WF["on"] == {
        "push": {"tags": ["v[0-9]+.[0-9]+.[0-9]+", "v[0-9]+.[0-9]+.[0-9]+rc[0-9]+"]}
    }
    assert WF["permissions"] == {"contents": "read"}
    assert WF["concurrency"]["cancel-in-progress"] is False
    assert "github.ref" in WF["concurrency"]["group"]


def test_job_order():
    needs = {job_id: job.get("needs", []) for job_id, job in JOBS.items()}
    needs = {job_id: {n} if isinstance(n, str) else set(n) for job_id, n in needs.items()}
    assert needs == {
        "build": set(),
        "attest": {"build"},
        "draft-release": {"build", "attest"},
        "publish-pypi": {"build", "draft-release"},
        "publish-release": {"build", "publish-pypi"},
        "publish-mcp-registry": {"build", "publish-release"},
        "verify": {"publish-release", "publish-mcp-registry"},
    }


def test_token_rights_per_job():
    rights = {job_id: job.get("permissions") for job_id, job in JOBS.items()}
    assert rights == {
        "build": None,
        "attest": {"id-token": "write", "attestations": "write", "artifact-metadata": "write"},
        "draft-release": {"contents": "write"},
        "publish-pypi": {"id-token": "write"},
        "publish-release": {"contents": "write"},
        "publish-mcp-registry": {"id-token": "write"},
        "verify": {"contents": "read", "attestations": "read"},
    }


def test_token_holding_jobs_run_no_repository_code():
    holders = {job_id for job_id, job in JOBS.items() if write_scopes(job)}
    assert holders == {
        "attest", "draft-release", "publish-pypi", "publish-release", "publish-mcp-registry",
    }  # fmt: skip
    for job_id in holders:
        job = JOBS[job_id]
        assert not _uses(job, "actions/checkout"), job_id
        run = run_text(job)
        for command in ("pip ", "uv ", "npx", "npm "):
            assert command not in run, (job_id, command)
        if job_id != "publish-mcp-registry":
            assert "curl" not in run, job_id
    assert "curl" in run_text(JOBS["publish-mcp-registry"])


def test_pypi_job_keeps_the_trusted_publisher_identity():
    job = JOBS["publish-pypi"]
    assert job["environment"]["name"] == "pypi"
    assert job["environment"]["url"] == "https://pypi.org/p/capitalcom-mcp"
    assert len(_uses(job, "pypa/gh-action-pypi-publish")) == 1
    download = _uses(job, "actions/download-artifact")
    assert [(s["with"]["name"], s["with"]["path"]) for s in download] == [("dist", "dist")]
    # The trusted publisher is registered for publish.yml: the job stays in this file.
    assert "uses" not in job


def test_registry_tool_is_versioned_and_checksummed():
    job = JOBS["publish-mcp-registry"]
    run = run_text(job)
    assert "/releases/download/v1.8.31/mcp-publisher_linux_amd64.tar.gz" in run
    assert "latest" not in run
    assert "sha256sum --check" in run
    assert run.index("sha256sum --check") < run.index("./mcp-publisher")
    digest = job["env"]["MCP_PUBLISHER_SHA256"]
    assert len(digest) == 64 and set(digest) <= set("0123456789abcdef")
    assert "./mcp-publisher login github-oidc" in run
    assert "./mcp-publisher publish" in run
    assert "https://pypi.org/pypi/capitalcom-mcp/" in run
    assert "release-meta" in [s["with"]["name"] for s in _uses(job, "actions/download-artifact")]


def test_registry_is_skipped_for_candidates_and_uses_its_environment():
    job = JOBS["publish-mcp-registry"]
    assert job["if"] == "needs.build.outputs.kind == 'final'"
    environment = job["environment"]
    assert (environment["name"] if isinstance(environment, dict) else environment) == "mcp-registry"
    # A skipped registry job must not skip verify.
    verify_if = JOBS["verify"]["if"]
    assert "needs.publish-release.result == 'success'" in verify_if
    assert "!cancelled()" in verify_if


def test_release_is_drafted_before_pypi_and_published_after():
    draft = run_text(JOBS["draft-release"])
    assert "--draft" in draft and "--verify-tag" in draft
    assert "--prerelease" in draft
    for job_id, job in JOBS.items():
        assert ("--draft=false" in run_text(job)) == (job_id == "publish-release"), job_id
    publish = run_text(JOBS["publish-release"])
    assert 'gh release edit "$TAG" --draft=false' in publish
    assert "--latest" in publish and "--latest=false" in publish


def test_draft_release_is_idempotent_and_refuses_a_published_release():
    run = run_text(JOBS["draft-release"])
    assert "--json isDraft" in run
    assert "--json assets" in run
    assert "--pattern SHA256SUMS" in run and "cmp -s" in run
    assert "release not found" in run
    # --clobber only on the incomplete-draft path; ::error:: for an unknown kind, on the published
    # path and on the different-files path (and on an unexpected gh error).
    incomplete = run.index("incomplete draft")
    create = run.index("gh release create")
    assert all(incomplete < i < create for i in _positions(run, "--clobber"))
    assert len(_positions(run, "--clobber")) == 2
    assert run.count("::error::") == 4


def _positions(text: str, needle: str) -> list[int]:
    found, start = [], 0
    while (i := text.find(needle, start)) != -1:
        found.append(i)
        start = i + 1
    return found


def test_attest_covers_every_release_file_and_the_sbom():
    job = JOBS["attest"]
    names = [s["with"]["name"] for s in _uses(job, "actions/download-artifact")]
    assert names == ["dist", "release-files"]
    attest = _uses(job, "actions/attest")
    assert len(attest) == 2
    provenance, sbom = (s["with"] for s in attest)
    assert provenance["subject-checksums"].endswith("SHA256SUMS")
    assert sbom["sbom-path"].endswith("sbom.cdx.json")
    assert ".whl" in sbom["subject-path"] and ".mcpb" in sbom["subject-path"]
    run = run_text(job)
    assert "sha256sum --check SHA256SUMS" in run
    for bundle in ("provenance.sigstore.json", "sbom.sigstore.json"):
        assert bundle in run
    upload = _uses(job, "actions/upload-artifact")
    assert len(upload) == 1 and upload[0]["with"]["name"] == "attestations"
    # The draft release carries the signature bundles.
    draft = [s["with"]["name"] for s in _uses(JOBS["draft-release"], "actions/download-artifact")]
    assert set(draft) == {"dist", "release-files", "release-meta", "attestations"}


def test_verify_job_is_read_only_and_runs_the_documented_commands():
    job = JOBS["verify"]
    assert write_scopes(job) == {}
    run = run_text(job)
    for command in (
        "python -m pip install --require-hashes -r ci/requirements-uv.txt",
        "uv sync --locked --group release",
        'gh release download "$TAG"',
        "sha256sum --check SHA256SUMS",
        "gh attestation verify",
        f'--signer-workflow "$REPO{REPO_WORKFLOW}"',
        '--source-ref "refs/tags/$TAG"',
        "--predicate-type https://cyclonedx.org/bom",
        'gh release verify "$TAG"',
        'gh release verify-asset "$TAG"',
        'pypi-attestations verify pypi --repository "https://github.com/$REPO"',
    ):
        assert command in run, command


def test_release_build_runs_the_network_check():
    job = JOBS["build"]
    assert job["uses"] == "$/.github/workflows/build.yml"
    assert job["with"] == {"release_tag": "${{ github.ref_name }}", "network_check": True}


# --- the draft-release step, run against a stub gh -----------------------------------------

DRAFT_STEP = "Create the draft, or refresh an existing draft"
TAG = "v1.2.3"
SUMS = "aa  capitalcom_mcp-1.2.3-py3-none-any.whl\nbb  capitalcom_mcp-1.2.3.tar.gz\n"
OTHER_FILES = (
    "capitalcom_mcp-1.2.3-py3-none-any.whl", "capitalcom_mcp-1.2.3.tar.gz",
    "capitalcom-mcp-v1.2.3.mcpb", "requirements.txt", "sbom.cdx.json", "api_surface.json",
    "provenance.sigstore.json", "sbom.sigstore.json",
)  # fmt: skip

# Answers from the scenario in $STUB/: state (none | draft | published | error), assets (the
# names listed on the release), draft-sums (the draft's SHA256SUMS), download-fails (present:
# the download fails). Every call is logged, one line per call, in $STUB/calls.
STUB_GH = r"""#!/bin/bash
printf '%s\n' "$*" >> "$STUB/calls"
case "$1 $2" in
  "release view")
    case "$*" in
      *isDraft*)
        case "$(cat "$STUB/state")" in
          none) echo "release not found" >&2; exit 1 ;;
          error) echo "HTTP 502: Bad Gateway" >&2; exit 1 ;;
          draft) echo true ;;
          published) echo false ;;
        esac ;;
      *assets*) cat "$STUB/assets" ;;
      *) echo "stub: unexpected view: $*" >&2; exit 2 ;;
    esac ;;
  "release download")
    [ -e "$STUB/download-fails" ] && { echo "HTTP 500" >&2; exit 1; }
    dir=""
    while [ $# -gt 0 ]; do
      if [ "$1" = --dir ]; then dir="$2"; fi
      shift
    done
    cp "$STUB/draft-sums" "${dir:-.}/SHA256SUMS" ;;
  "release create" | "release upload" | "release edit") ;;
  *) echo "stub: unexpected call: $*" >&2; exit 2 ;;
esac
"""


def _draft_body() -> str:
    steps = [s for s in JOBS["draft-release"]["steps"] if s.get("name") == DRAFT_STEP]
    assert len(steps) == 1
    return steps[0]["run"]


def _run_draft(tmp_path: Path, state: str, kind: str = "final", assets: str = "",
               draft_sums: str = SUMS, download_fails: bool = False):  # fmt: skip
    work, stub, bin_dir, temp = (tmp_path / d for d in ("work", "stub", "bin", "temp"))
    for d in (work / "files", work / "meta", stub, bin_dir, temp):
        d.mkdir(parents=True)
    # The job's layout: dist, release-files and attestations in files/, release-meta in meta/.
    for name in OTHER_FILES:
        (work / "files" / name).write_text(name, encoding="utf-8")
    (work / "files" / "SHA256SUMS").write_text(SUMS, encoding="utf-8")
    (work / "meta" / "release-notes.md").write_text("notes", encoding="utf-8")
    (work / "meta" / "server.json").write_text("{}", encoding="utf-8")
    (stub / "state").write_text(state, encoding="utf-8")
    (stub / "assets").write_text(assets, encoding="utf-8")
    (stub / "draft-sums").write_text(draft_sums, encoding="utf-8")
    (stub / "calls").write_text("", encoding="utf-8")
    if download_fails:
        (stub / "download-fails").write_text("", encoding="utf-8")
    gh = bin_dir / "gh"
    gh.write_text(STUB_GH, encoding="utf-8")
    gh.chmod(0o755)
    script = tmp_path / "step.sh"
    script.write_text(_draft_body(), encoding="utf-8")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "STUB": str(stub),
        "RUNNER_TEMP": str(temp),
        "TAG": TAG,
        "KIND": kind,
        "GH_TOKEN": "stub-token",
        "GH_REPO": "owner/repo",
    }
    # GitHub runs a bash step as: bash --noprofile --norc -eo pipefail <file>
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=work, env=env, capture_output=True, text=True, check=False,
    )  # fmt: skip
    calls = (stub / "calls").read_text(encoding="utf-8").splitlines()
    return result, calls


def _writes(calls: list[str]) -> list[str]:
    return [c for c in calls if c.startswith(("release create", "release upload"))]


windows = pytest.mark.skipif(sys.platform == "win32", reason="runs the bash step")


@windows
def test_draft_step_creates_a_final_draft_and_uploads_the_sums_last(tmp_path):
    result, calls = _run_draft(tmp_path, "none")
    assert result.returncode == 0, result.stdout + result.stderr
    writes = _writes(calls)
    assert len(writes) == 2
    create, last = writes
    assert create.startswith(f"release create {TAG} --draft --verify-tag")
    assert "--prerelease" not in create
    assert "SHA256SUMS" not in create
    for name in OTHER_FILES:
        assert f"files/{name}" in create, name
    assert last.startswith(f"release upload {TAG} files/SHA256SUMS")


@windows
def test_draft_step_marks_a_candidate_as_prerelease(tmp_path):
    result, calls = _run_draft(tmp_path, "none", kind="candidate")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--prerelease" in _writes(calls)[0]


@windows
def test_draft_step_leaves_a_complete_draft_with_the_same_files(tmp_path):
    result, calls = _run_draft(tmp_path, "draft", assets="x.whl\nSHA256SUMS\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _writes(calls) == []
    assert any(c.startswith(f"release download {TAG} --pattern SHA256SUMS") for c in calls)


@windows
def test_draft_step_refuses_a_complete_draft_with_different_files(tmp_path):
    result, calls = _run_draft(
        tmp_path, "draft", assets="SHA256SUMS\n", draft_sums=SUMS.replace("aa", "cc")
    )
    assert result.returncode != 0
    assert "::error::" in result.stdout
    # The message is true after "Re-run all jobs", before or after PyPI, and gives no advice
    # that the run cannot follow: it points to the Recovery section.
    assert "differ from the files already in the draft" in result.stdout
    assert '"Re-run all jobs"' in result.stdout
    assert "The draft was not changed" in result.stdout
    assert "cannot finish" not in result.stdout
    assert "Recovery" in result.stdout and "RELEASING.md" in result.stdout
    assert "Re-run failed jobs" not in result.stdout
    assert _writes(calls) == []


@windows
def test_draft_step_fails_when_a_listed_sums_file_cannot_be_downloaded(tmp_path):
    result, calls = _run_draft(tmp_path, "draft", assets="SHA256SUMS\n", download_fails=True)
    assert result.returncode != 0
    assert _writes(calls) == []


@windows
def test_draft_step_completes_an_incomplete_draft_sums_last(tmp_path):
    result, calls = _run_draft(tmp_path, "draft", assets="x.whl\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not any(c.startswith("release download") for c in calls)
    writes = _writes(calls)
    assert len(writes) == 2
    others, last = writes
    assert others.startswith(f"release upload {TAG} ") and "--clobber" in others
    assert "SHA256SUMS" not in others
    for name in OTHER_FILES:
        assert f"files/{name}" in others, name
    assert last.startswith(f"release upload {TAG} files/SHA256SUMS")


@windows
def test_draft_step_refuses_a_published_release(tmp_path):
    result, calls = _run_draft(tmp_path, "published")
    assert result.returncode != 0
    assert "::error::" in result.stdout
    assert _writes(calls) == []


@windows
def test_draft_step_fails_on_an_unexpected_gh_error(tmp_path):
    result, calls = _run_draft(tmp_path, "error")
    assert result.returncode != 0
    assert _writes(calls) == []


def _run_publish(tmp_path: Path, kind: str):
    stub, bin_dir = tmp_path / "stub", tmp_path / "bin"
    for d in (stub, bin_dir):
        d.mkdir()
    (stub / "calls").write_text("", encoding="utf-8")
    gh = bin_dir / "gh"
    gh.write_text(STUB_GH, encoding="utf-8")
    gh.chmod(0o755)
    script = tmp_path / "step.sh"
    steps = [s for s in JOBS["publish-release"]["steps"] if s.get("name") == "Publish the draft"]
    assert len(steps) == 1
    script.write_text(steps[0]["run"], encoding="utf-8")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "STUB": str(stub),
        "TAG": TAG,
        "KIND": kind,
    }
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
    )  # fmt: skip
    return result, (stub / "calls").read_text(encoding="utf-8").splitlines()


@windows
@pytest.mark.parametrize(
    ("kind", "flag"), [("final", "--latest"), ("candidate", "--latest=false")]
)
def test_publish_step_marks_only_a_final_release_as_latest(tmp_path, kind, flag):
    result, calls = _run_publish(tmp_path, kind)
    assert result.returncode == 0, result.stdout + result.stderr
    assert calls == [f"release edit {TAG} --draft=false {flag}"]


# A lost job output arrives as an empty KIND. It must stop the job, not pass as one of the kinds.
@windows
@pytest.mark.parametrize("kind", ["", "Final", "rc"])
def test_publish_step_refuses_an_unknown_kind(tmp_path, kind):
    result, calls = _run_publish(tmp_path, kind)
    assert result.returncode != 0
    assert "::error::" in result.stdout
    assert calls == []


@windows
@pytest.mark.parametrize("state", ["none", "draft"])
@pytest.mark.parametrize("kind", ["", "Final", "rc"])
def test_draft_step_refuses_an_unknown_kind(tmp_path, state, kind):
    result, calls = _run_draft(tmp_path, state, kind=kind)
    assert result.returncode != 0
    assert "::error::" in result.stdout
    assert calls == []
