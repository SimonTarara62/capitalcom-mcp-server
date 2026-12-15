"""Offline guards for scripts/audit_lock.py (audits exactly what uv.lock pins)."""

import importlib.util
import json
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("audit_lock", ROOT / "scripts" / "audit_lock.py")
assert _spec and _spec.loader
al = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(al)

TODAY = date(2026, 12, 15)


def test_parse_ignores_reads_ids_and_skips_comments():
    text = (
        "# header\n"
        "\n"
        "PYSEC-2099-1 | not reachable from the server | review by 2027-01-31\n"
        "  GHSA-aaaa-bbbb-cccc|no fix yet|review by 2026-12-15  \n"
    )
    assert al.parse_ignores(text, TODAY) == ["PYSEC-2099-1", "GHSA-aaaa-bbbb-cccc"]


def test_an_ignore_without_a_reason_is_refused():
    with pytest.raises(ValueError, match="PYSEC-1 \\|  \\| review by 2027-01-01"):
        al.parse_ignores("PYSEC-1 |  | review by 2027-01-01\n", TODAY)


def test_an_ignore_without_a_review_date_is_refused():
    for line in (
        "PYSEC-1 | a reason",
        "PYSEC-1 | a reason | someday",
        "PYSEC-1 | r | review by 2027-02-30",
    ):
        with pytest.raises(ValueError, match="PYSEC-1"):
            al.parse_ignores(line + "\n", TODAY)


def test_an_ignore_with_extra_fields_is_refused():
    with pytest.raises(ValueError, match="PYSEC-1 \\| a \\| b \\| review by 2027-01-01"):
        al.parse_ignores("PYSEC-1 | a | b | review by 2027-01-01\n", TODAY)


def test_an_ignore_past_its_review_date_is_refused():
    with pytest.raises(ValueError) as err:
        al.parse_ignores("PYSEC-1 | a reason | review by 2026-12-14\n", TODAY)
    assert "PYSEC-1" in str(err.value)
    assert "2026-12-14" in str(err.value)


def _check_ignore_file(text: str) -> None:
    """Every entry is read, and each has a reason and a real review date (expiry is the audit's)."""
    entries = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    ids = al.parse_ignores(text, date.min)  # refuses a line without a reason or a review date
    assert len(ids) == len(entries)


def test_committed_ignore_file_parses():
    _check_ignore_file((ROOT / "ci" / "audit-ignore.txt").read_text(encoding="utf-8"))


def test_the_ignore_file_check_accepts_an_accepted_advisory():
    text = (ROOT / "ci" / "audit-ignore.txt").read_text(encoding="utf-8")
    _check_ignore_file(text + "GHSA-aaaa-bbbb-cccc | not reachable | review by 2027-03-01\n")


def test_the_ignore_file_check_refuses_an_entry_without_a_reason():
    with pytest.raises(ValueError):
        _check_ignore_file("GHSA-aaaa-bbbb-cccc |  | review by 2027-03-01\n")


def test_strip_markers_removes_environment_markers_only():
    export = (
        "aiofile==3.14.0 \\\n"
        "    --hash=sha256:aaaa\n"
        "pywin32==312 ; sys_platform == 'win32' \\\n"
        "    --hash=sha256:bbbb \\\n"
        "    --hash=sha256:cccc\n"
        "httpx2-jsfetch==1.0 ; python_full_version >= '3.12' and sys_platform == 'emscripten' \\\n"
        "    --hash=sha256:dddd\n"
        "# a comment ; kept\n"
    )
    assert al.strip_markers(export) == (
        "aiofile==3.14.0 \\\n"
        "    --hash=sha256:aaaa\n"
        "pywin32==312 \\\n"
        "    --hash=sha256:bbbb \\\n"
        "    --hash=sha256:cccc\n"
        "httpx2-jsfetch==1.0 \\\n"
        "    --hash=sha256:dddd\n"
        "# a comment ; kept\n"
    )


def _fake_run(calls: list[list[str]], audit: subprocess.CompletedProcess[str]) -> Any:
    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[0] == "uv":
            return subprocess.CompletedProcess(
                cmd, 0, "pkg==1.0 ; sys_platform == 'win32' \\\n", ""
            )
        return audit

    return run


def _use(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ignore: str, audit: Any
) -> list[list[str]]:
    calls: list[list[str]] = []
    ignore_file = tmp_path / "audit-ignore.txt"
    ignore_file.write_text(ignore, encoding="utf-8")
    monkeypatch.setattr(al, "IGNORE_FILE", ignore_file)
    monkeypatch.setattr(al.subprocess, "run", _fake_run(calls, audit))
    return calls


def test_runtime_audit_passes_ignores_and_returns_the_exit_code(monkeypatch, tmp_path):
    done = subprocess.CompletedProcess([], 1, "", "")
    calls = _use(monkeypatch, tmp_path, "PYSEC-9 | r | review by 2999-01-01\n", done)
    assert al.main([]) == 1
    export, audit = calls
    assert export[:2] == ["uv", "export"]
    assert "--all-extras" not in export
    assert "--require-hashes" in audit
    assert "--disable-pip" in audit
    assert audit[audit.index("--ignore-vuln") + 1] == "PYSEC-9"


def test_report_all_prints_each_finding_as_a_warning_and_returns_zero(
    monkeypatch, tmp_path, capsys
):
    payload = {
        "dependencies": [
            {"name": "ok", "version": "1", "vulns": []},
            {
                "name": "ruff",
                "version": "0.1",
                "vulns": [
                    {"id": "PYSEC-1", "fix_versions": ["0.2", "0.3"]},
                    {"id": "PYSEC-2", "fix_versions": []},
                ],
            },
        ],
        "fixes": [],
    }
    done = subprocess.CompletedProcess([], 1, json.dumps(payload), "")
    calls = _use(monkeypatch, tmp_path, "", done)
    assert al.main(["--report-all"]) == 0
    assert "--all-extras" in calls[0]
    assert "--all-groups" in calls[0]
    assert "--format" in calls[1]
    out = capsys.readouterr().out.splitlines()
    assert "::warning::ruff 0.1: PYSEC-1 (fixed in 0.2, 0.3)" in out
    assert "::warning::ruff 0.1: PYSEC-2 (no fix yet)" in out


def test_report_all_does_not_mistake_a_pip_audit_failure_for_no_findings(
    monkeypatch, tmp_path, capsys
):
    broken = subprocess.CompletedProcess([], 1, "", "ConnectionError: no network")
    _use(monkeypatch, tmp_path, "", broken)
    assert al.main(["--report-all"]) != 0
    assert "no network" in capsys.readouterr().err


def test_a_bad_ignore_file_is_one_line_on_stderr_and_exit_2(monkeypatch, tmp_path, capsys):
    _use(monkeypatch, tmp_path, "PYSEC-1 | no date\n", subprocess.CompletedProcess([], 0, "", ""))
    assert al.main([]) == 2
    err = capsys.readouterr().err
    assert "PYSEC-1 | no date" in err
    assert "Traceback" not in err


def test_runtime_audit_is_strict_so_a_skipped_package_fails(monkeypatch, tmp_path):
    calls = _use(monkeypatch, tmp_path, "", subprocess.CompletedProcess([], 0, "", ""))
    al.main([])
    assert "--strict" in calls[1]


def test_report_all_is_not_strict(monkeypatch, tmp_path):
    calls = _use(
        monkeypatch, tmp_path, "", subprocess.CompletedProcess([], 0, '{"dependencies": []}', "")
    )
    al.main(["--report-all"])
    assert "--strict" not in calls[1]


def test_report_all_warns_about_a_package_it_could_not_audit(monkeypatch, tmp_path, capsys):
    payload = {
        "dependencies": [
            {
                "name": "ghost",
                "skip_reason": "Dependency not found on PyPI and could not be audited: ghost (1.0)",
            },
            {
                "name": "ruff",
                "version": "0.1",
                "vulns": [{"id": "PYSEC-1", "fix_versions": ["0.2"]}],
            },
        ]
    }
    _use(monkeypatch, tmp_path, "", subprocess.CompletedProcess([], 1, json.dumps(payload), ""))
    assert al.main(["--report-all"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert (
        "::warning::ghost: not audited (Dependency not found on PyPI and could not be audited: ghost (1.0))"
        in out
    )
    assert "::warning::ruff 0.1: PYSEC-1 (fixed in 0.2)" in out
