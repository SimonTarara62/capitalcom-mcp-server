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
