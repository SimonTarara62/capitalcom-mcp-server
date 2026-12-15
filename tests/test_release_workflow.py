"""Offline guards on the release workflow (publish.yml): trigger, job order, rights, commands.

The workflow cannot run before a tag is pushed, so these text checks are its only test here.
"""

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
    create, upload, refuse = (
        run.index("gh release create"),
        run.index("--clobber"),
        run.index("::error::"),
    )
    assert run.count("--clobber") == 1
    # The draft branch uploads, the published branch fails, a missing release is created.
    assert run.index("isDraft") < upload < refuse < create
    assert "release not found" in run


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
