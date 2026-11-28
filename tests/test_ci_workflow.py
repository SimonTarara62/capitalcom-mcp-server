"""Offline guard on the shape of the CI end-to-end job (text-level, no YAML dependency)."""

from pathlib import Path

CI = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml").read_text(
    encoding="utf-8"
)
E2E = CI.split("\n  e2e:\n", 1)[1]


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
