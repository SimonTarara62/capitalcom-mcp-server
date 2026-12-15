"""Offline guards on the GitHub workflows: the e2e job's rules, pins, the lock, the build."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests._workflows import all_names, load, run_text, text, uses_lines, write_scopes

ROOT = Path(__file__).resolve().parents[1]
CI = text("ci.yml")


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


def test_matrix_matches_classifiers():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    classifiers = re.findall(r'"Programming Language :: Python :: (3\.\d+)"', pyproject)
    m = re.search(r"python-version:\s*\[([^\]]*)\]", CI)
    assert m, "no python-version matrix found in ci.yml"
    matrix = re.findall(r"3\.\d+", m.group(1))
    assert matrix == classifiers == ["3.11", "3.12", "3.13", "3.14"]


def test_every_workflow_declares_read_only_workflow_permissions():
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text(encoding="utf-8")
        block = re.search(r"^permissions:\n((?:[ \t]+\S.*\n|[ \t]*\n)+)", text, re.MULTILINE)
        assert block, f"{wf.name}: no workflow-level permissions block"
        assert not re.search(r":\s*write\b", block.group(1)), f"{wf.name}: write at workflow level"
        assert re.search(r"^\s+contents:\s*read\b", block.group(1), re.MULTILINE), wf.name


# --- every workflow -------------------------------------------------------------------------

CHECKED = all_names()
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}\s+#\s*v\d+(\.\d+){0,2}\S*$")
LOCAL_WORKFLOW = re.compile(r"^\$/\.github/workflows/[\w.-]+\.yml$")


def _steps(name: str) -> list[tuple[str, dict]]:
    return [
        (job_id, step)
        for job_id, job in load(name)["jobs"].items()
        for step in job.get("steps", [])
    ]


def _commands(run: str) -> list[str]:
    """Shell lines of a run body, with backslash continuations joined."""
    return run.replace("\\\n", " ").splitlines()


def test_the_rules_cover_every_workflow():
    assert {"ci.yml", "build.yml", "audit.yml", "publish.yml"} <= set(CHECKED)


def test_every_action_is_pinned_to_a_commit_with_a_version_comment():
    for name in CHECKED:
        lines = uses_lines(name)
        assert lines, name
        for line in lines:
            assert LOCAL_WORKFLOW.match(line) or PINNED.match(line), f"{name}: {line}"


def test_only_allowed_action_owners():
    allowed = {"actions", "github", "pypa", "zizmorcore"}
    for name in CHECKED:
        for line in uses_lines(name):
            if not LOCAL_WORKFLOW.match(line):
                assert line.split("/", 1)[0] in allowed, f"{name}: {line}"


def test_checkout_never_persists_credentials():
    seen = 0
    for name in CHECKED:
        for job_id, step in _steps(name):
            if step.get("uses", "").startswith("actions/checkout@"):
                seen += 1
                assert step.get("with", {}).get("persist-credentials") is False, (name, job_id)
    assert seen


def test_no_floating_downloads():
    for name in CHECKED:
        body = text(name)
        assert "npx -y" not in body, name
        assert "pip install --upgrade" not in body, name
        assert "/releases/latest/" not in body, name
        assert not re.search(r"curl[^\n|]*\|\s*(tar|sh|bash)\b", body), name


def test_pip_installs_require_hashes():
    seen = 0
    for name in CHECKED:
        for job_id, job in load(name)["jobs"].items():
            if job_id == "canary":
                continue
            for line in _commands(run_text(job)):
                if "pip install" in line:
                    seen += 1
                    assert "--require-hashes" in line, f"{name} {job_id}: {line}"
    assert seen


def test_no_expression_inside_a_run_body():
    for name in CHECKED:
        for job_id, step in _steps(name):
            assert "${{" not in step.get("run", ""), f"{name} {job_id}: pass it through env"


def test_no_dependency_cache():
    for name in CHECKED:
        for job_id, step in _steps(name):
            uses = step.get("uses", "")
            assert "actions/cache" not in uses, (name, job_id)
            if uses.startswith(("actions/setup-python@", "actions/setup-node@")):
                assert "cache" not in step.get("with", {}), (name, job_id)
            if uses.startswith("actions/setup-node@"):
                assert step["with"].get("package-manager-cache") is False, (name, job_id)


def test_every_job_has_a_timeout():
    # The glama workflows keep their behaviour.
    for name in ("ci.yml", "build.yml", "audit.yml", "publish.yml"):
        for job_id, job in load(name)["jobs"].items():
            if "uses" not in job:  # a job that calls a reusable workflow cannot set one
                assert isinstance(job.get("timeout-minutes"), int), (name, job_id)


def test_no_job_holds_a_write_scope():
    # The release workflow's rights are fixed job by job in tests/test_release_workflow.py.
    for name in CHECKED:
        if name == "publish.yml":
            continue
        for job_id, job in load(name)["jobs"].items():
            assert write_scopes(job) == {}, (name, job_id)


# --- ci.yml ---------------------------------------------------------------------------------

CI_JOBS = load("ci.yml")["jobs"]
REQUIRED = {"test", "supply-chain", "zizmor", "build", "docker"}


def test_ci_jobs():
    assert set(CI_JOBS) == {
        "test", "supply-chain", "zizmor", "dependency-review", "build", "docker", "canary",
        "e2e", "required",
    }  # fmt: skip


def test_test_job_name_is_unchanged():
    job = CI_JOBS["test"]
    assert job["name"] == "lint + types + offline tests"
    assert job["strategy"]["matrix"] == {"python-version": ["3.11", "3.12", "3.13", "3.14"]}


def test_test_job_installs_from_the_lock():
    run = run_text(CI_JOBS["test"])
    assert "uv sync --locked --extra dev --python" in run
    for command in ("make lint typecheck", "pytest -q", "make wiki-check"):
        assert command in run
    assert "pip install -e" not in run


def test_required_job_gates_on_every_check():
    job = CI_JOBS["required"]
    assert job["name"] == "required checks"
    assert set(job["needs"]) == REQUIRED
    assert job["if"] == "always()"
    assert "toJSON(needs)" in str(job["steps"])


def _gate_body() -> str:
    steps = [s for s in CI_JOBS["required"]["steps"] if "run" in s]
    assert len(steps) == 1
    return steps[0]["run"]


def _run_gate(tmp_path, results: dict[str, str], body: str | None = None):
    script = tmp_path / "gate.sh"
    script.write_text(body if body is not None else _gate_body(), encoding="utf-8")
    needs = {job: {"result": result, "outputs": {}} for job, result in results.items()}
    # GitHub runs a bash step as: bash --noprofile --norc -eo pipefail <file>
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        env={**os.environ, "NEEDS": json.dumps(needs)},
        capture_output=True,
        text=True,
        check=False,
    )


ALL_GREEN = dict.fromkeys(sorted(REQUIRED), "success")


@pytest.mark.skipif(sys.platform == "win32", reason="runs the bash step")
def test_required_gate_passes_when_every_check_succeeded(tmp_path):
    result = _run_gate(tmp_path, ALL_GREEN)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="runs the bash step")
@pytest.mark.parametrize("outcome", ["failure", "cancelled", "skipped"])
@pytest.mark.parametrize("job", sorted(REQUIRED))
def test_required_gate_fails_when_one_check_did_not_succeed(tmp_path, job, outcome):
    result = _run_gate(tmp_path, {**ALL_GREEN, job: outcome})
    assert result.returncode != 0
    assert "not every required check succeeded" in result.stdout + result.stderr
    assert job in result.stdout + result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="runs the bash step")
def test_required_gate_fails_when_a_check_is_missing(tmp_path):
    result = _run_gate(tmp_path, {k: v for k, v in ALL_GREEN.items() if k != "docker"})
    assert result.returncode != 0


def test_supply_chain_job_checks_the_lock_and_audits_it():
    job = CI_JOBS["supply-chain"]
    assert job["name"] == "lock + audit"
    run = run_text(job)
    assert "uv lock --check" in run
    assert ".venv/bin/python scripts/audit_lock.py\n" in run + "\n"
    assert ".venv/bin/python scripts/audit_lock.py --report-all" in run


def test_zizmor_runs_without_a_write_scope():
    steps = CI_JOBS["zizmor"]["steps"]
    action = [s for s in steps if s.get("uses", "").startswith("zizmorcore/zizmor-action@")]
    assert len(action) == 1
    assert action[0]["with"]["advanced-security"] is False


def test_canary_never_runs_on_pull_requests_or_pushes():
    job = CI_JOBS["canary"]
    assert (
        job["if"] == "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'"
    )
    assert 'pip install -e ".[dev]"' in run_text(job)
    assert job["strategy"]["matrix"]["python-version"] == ["3.11", "3.12", "3.13", "3.14"]


def test_dependency_review_runs_on_pull_requests_and_fails_on_moderate():
    job = CI_JOBS["dependency-review"]
    assert job["name"] == "dependency review"
    assert job["if"] == "github.event_name == 'pull_request'"
    assert job["permissions"] == {"contents": "read"}
    review = [
        s for s in job["steps"] if s.get("uses", "").startswith("actions/dependency-review-action@")
    ]
    assert len(review) == 1
    assert review[0]["with"]["fail-on-severity"] == "moderate"


def test_build_is_the_shared_reusable_workflow():
    job = CI_JOBS["build"]
    # GitHub's self-repository form of ./.github/workflows/build.yml (zizmor: self-repository)
    assert job["uses"] == "$/.github/workflows/build.yml"
    assert job["permissions"] == {"contents": "read"}
    dispatch = load("ci.yml")["on"]["workflow_dispatch"]["inputs"]["network_check"]
    assert dispatch["type"] == "boolean" and dispatch["default"] is False


def test_docker_job_builds_introspects_and_checks_the_user():
    job = CI_JOBS["docker"]
    assert job["name"] == "docker image"
    run = run_text(job)
    assert "docker build -t capitalcom-mcp:ci ." in run
    assert "scripts/introspect_stdio.py --min-tools 40 -- docker run --rm -i capitalcom-mcp:ci" in run
    assert 'test "$(id -u)" = 10001' in run


def test_image_checks_wait_for_the_answer_instead_of_piping_printf():
    # ``printf ... | docker run -i`` closes the server's input at once and the server can drop
    # the tools/list answer that is still pending; the script keeps the input open until it
    # has its answers. glama-repro.yml is a manual diagnostic with its own output; it is left.
    for name in ("ci.yml", "glama-introspect.yml"):
        for job in load(name)["jobs"].values():
            assert not ("printf" in run_text(job) and "docker run" in run_text(job)), name
    step = next(
        s for s in CI_JOBS["docker"]["steps"] if s.get("name") == "Introspect over stdio with no credentials"
    )
    assert "python3 scripts/introspect_stdio.py --min-tools 40 --" in step["run"]


def test_e2e_installs_from_the_lock():
    run = run_text(CI_JOBS["e2e"])
    assert "uv sync --locked --extra dev" in run
    assert "pip install -e" not in run


# --- build.yml ------------------------------------------------------------------------------


def _build() -> dict:
    return load("build.yml")


def test_build_is_a_reusable_workflow_with_its_inputs_and_output():
    call = _build()["on"]["workflow_call"]
    assert set(_build()["on"]) == {"workflow_call"}
    tag, network = call["inputs"]["release_tag"], call["inputs"]["network_check"]
    assert (tag["type"], tag["default"], tag["required"]) == ("string", "", False)
    assert (network["type"], network["default"], network["required"]) == ("boolean", False, False)
    assert "kind" in call["outputs"]
    assert set(_build()["jobs"]) == {"dist", "bundle-smoke"}


def test_dist_job_builds_everything_from_the_lock():
    job = _build()["jobs"]["dist"]
    assert job["name"] == "distribution + bundle"
    assert job["permissions"] == {"contents": "read"}
    run = run_text(job)
    for command in (
        "python -m pip install --require-hashes -r ci/requirements-uv.txt",
        "uv sync --locked --extra dev --group release",
        "scripts/release_tools.py check-tag",
        "uv build --build-constraints ci/requirements-build.txt --require-hashes",
        "twine check",
        "scripts/audit_lock.py",
        "scripts/release_tools.py requirements --dist dist",
        "--format cyclonedx1.5 --preview-features sbom-export",
        "make bundle BUNDLE_NAME=",
        "tests/snapshots/api_surface.json",
        "scripts/release_tools.py sums",
        "scripts/release_tools.py notes",
    ):
        assert command in run, command
    artifacts = {
        s["with"]["name"]: s["with"]["path"]
        for s in job["steps"]
        if s.get("uses", "").startswith("actions/upload-artifact@")
    }
    assert set(artifacts) == {"dist", "release-files", "release-meta"}
    for file in ("requirements.txt", "sbom.cdx.json", "api_surface.json", "SHA256SUMS", ".mcpb"):
        assert file in artifacts["release-files"], file
    for file in ("release-notes.md", "server.json"):
        assert file in artifacts["release-meta"], file


def test_build_proves_a_wrong_hash_is_refused():
    run = run_text(_build()["jobs"]["dist"])
    assert run.count("pip download --require-hashes") == 2
    assert "DO NOT MATCH THE HASHES" in run


def test_bundle_smoke_covers_three_systems_two_pythons_and_the_uv_floor():
    job = _build()["jobs"]["bundle-smoke"]
    assert job["name"] == "bundle smoke"
    assert job["needs"] == "dist"
    matrix = job["strategy"]["matrix"]
    assert matrix["os"] == ["ubuntu-latest", "macos-latest", "windows-latest"]
    assert matrix["python"] == ["3.11", "3.14"]
    assert matrix["uv-requirements"] == ["ci/requirements-uv.txt"]
    assert matrix["include"] == [
        {"os": "ubuntu-latest", "python": "3.11", "uv-requirements": "ci/floor/uv.pin"}
    ]
    run = run_text(job)
    assert "python -m zipfile -e" in run and '"bundle dir"' in run
    assert 'scripts/smoke_bundle.py "bundle dir" --tools 42' in run
    assert "make " not in run
    smoke = [s for s in job["steps"] if "smoke_bundle.py" in s.get("run", "")]
    assert len(smoke) == 1
    assert smoke[0]["env"]["UV_PYTHON"] == "${{ matrix.python }}"
    assert smoke[0]["env"]["UV_PYTHON_DOWNLOADS"] == "never"


def test_network_check_wraps_the_smoke_and_always_removes_the_chain():
    steps = _build()["jobs"]["bundle-smoke"]["steps"]
    by_name = {s.get("name"): s for s in steps}
    restrict = by_name["Restrict the network (ubuntu, network check)"]
    remove = by_name["Remove the network restriction"]
    assert "inputs.network_check" in restrict["if"] and "runner.os == 'Linux'" in restrict["if"]
    assert remove["if"].startswith("always()") and "inputs.network_check" in remove["if"]
    assert steps.index(restrict) < steps.index(remove)
    for host in ("files.pythonhosted.org", "pypi.org"):
        assert host in restrict["run"]
    for step, verb in ((restrict, "-N"), (remove, "-X")):
        assert "for ipt in iptables ip6tables; do" in step["run"]
        assert f'sudo "$ipt" {verb} SMOKE_EGRESS' in step["run"]


# --- the lock, audit, dependabot ------------------------------------------------------------


def _uv_calls() -> list[tuple[str, str, str]]:
    """(source, make target or "", command) for every uv export/sync/lock call."""
    calls: list[tuple[str, str, str]] = []
    for name in CHECKED:
        for job in load(name)["jobs"].values():
            calls += [(name, "", line) for line in _commands(run_text(job))]
    target = ""
    for line in (ROOT / "Makefile").read_text(encoding="utf-8").splitlines():
        head = re.match(r"^([\w-]+):", line)
        if head:
            target = head.group(1)
        elif line.startswith("\t"):
            calls.append(("Makefile", target, line))
    for script in sorted((ROOT / "scripts").glob("*.py")):
        for literal in re.findall(r'\[\s*"uv",[^\]]*\]', script.read_text(encoding="utf-8")):
            calls.append((script.name, "", " ".join(re.findall(r'"([^"]*)"', literal))))
    found = []
    for source, where, line in calls:
        for match in re.finditer(r"\buv\s+(export|sync|lock)\b[^;&|]*", line):
            found.append((source, where, match.group(0)))
    return found


def test_everything_built_uses_the_lock_as_it_is():
    calls = _uv_calls()
    kinds = {command.split()[1] for _, _, command in calls}
    assert kinds == {"export", "sync", "lock"}, kinds
    for source, where, command in calls:
        verb = command.split()[1]
        if verb == "export":
            assert "--frozen" in command.split(), (source, command)
        elif verb == "sync":
            assert "--locked" in command.split(), (source, command)
        elif "--check" not in command.split():
            assert (source, where) in {("build_bundle.py", ""), ("Makefile", "lock")}, (
                source, where, command,
            )  # fmt: skip


def test_audit_workflow_can_fail():
    body = text("audit.yml")
    assert "continue-on-error" not in body
    run = "\n".join(run_text(job) for job in load("audit.yml")["jobs"].values())
    assert "scripts/audit_lock.py\n" in run + "\n"
    assert "scripts/audit_lock.py --report-all" in run
    triggers = load("audit.yml")["on"]
    assert triggers["push"]["branches"] == ["main"] and "schedule" in triggers


def test_dependabot_sources():
    config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    updates = {(u["package-ecosystem"], u["directory"]): u for u in config["updates"]}
    assert set(updates) == {
        ("uv", "/"), ("pip", "/ci"), ("npm", "/ci/mcpb"), ("docker", "/"),
        ("github-actions", "/"),
    }  # fmt: skip
    for update in updates.values():
        assert update["schedule"]["interval"] == "weekly"
        assert update["cooldown"] == {"default-days": 7}
    uv = updates[("uv", "/")]
    assert uv["versioning-strategy"] == "lockfile-only"
    assert [group["patterns"] for group in uv["groups"].values()] == [["*"]]


def test_bundle_packer_tree_holds_no_tmp_with_a_published_advisory():
    # The packer's interactive prompt depends on external-editor, which asks for tmp ^0.0.33.
    # Every tmp below 0.2.6 has a published advisory (GHSA-52f5-9888-hmc6, GHSA-ph9p-34f9-6g65).
    # The override in ci/mcpb/package.json lifts it; a lock written without it goes back.
    lock = json.loads((ROOT / "ci" / "mcpb" / "package-lock.json").read_text(encoding="utf-8"))
    packages = lock["packages"]
    assert "node_modules/@anthropic-ai/mcpb" in packages, "the lock no longer lists the packer"
    for path, meta in packages.items():
        if path.rsplit("node_modules/", 1)[-1] != "tmp":
            continue
        version = tuple(int(n) for n in re.match(r"(\d+)\.(\d+)\.(\d+)", meta["version"]).groups())
        assert version >= (0, 2, 6), f"{path} is locked at {meta['version']}"
