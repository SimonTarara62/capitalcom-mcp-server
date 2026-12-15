#!/usr/bin/env python3
"""Audit exactly what uv.lock pins (standard library only; needs pip-audit).

audit_lock.py              audit the runtime tree; a known advisory fails the run
                           unless ci/audit-ignore.txt lists it with a reason and a date
audit_lock.py --report-all audit everything in the lock (extras and groups too) and
                           print each finding as a ::warning:: line; never fails on findings
"""

import json
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IGNORE_FILE = ROOT / "ci" / "audit-ignore.txt"

EXPORT = [
    "uv",
    "export",
    "--frozen",
    "--no-emit-project",
    "--no-header",
    "--no-annotate",
    "--format",
    "requirements.txt",
]
_REVIEW = re.compile(r"review by (\d{4}-\d{2}-\d{2})")
_MARKER = re.compile(r"^(\S+==\S+) ; .*?( \\)?$", re.MULTILINE)


def parse_ignores(text: str, today: date) -> list[str]:
    """Return the advisory ids of an ignore file; refuse a line that is malformed or past its date."""
    ids: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = [f.strip() for f in line.split("|")]
        if len(fields) != 3 or not all(fields[:2]):
            raise ValueError(
                f"audit ignore line must be 'ID | reason | review by YYYY-MM-DD': {raw!r}"
            )
        advisory, _reason, review = fields
        match = _REVIEW.fullmatch(review)
        if not match:
            raise ValueError(
                f"audit ignore line must be 'ID | reason | review by YYYY-MM-DD': {raw!r}"
            )
        try:
            due = date.fromisoformat(match.group(1))
        except ValueError:
            raise ValueError(f"audit ignore line has no real review date: {raw!r}") from None
        if due < today:
            raise ValueError(
                f"audit ignore {advisory} was due for review on {due}; review it again"
            )
        ids.append(advisory)
    return ids


def strip_markers(export: str) -> str:
    """Drop the '; <environment marker>' of each requirement so every locked package is audited here.

    The lock is universal, but pip-audit skips an entry whose marker is false on this machine.
    """
    return _MARKER.sub(lambda m: m.group(1) + (m.group(2) or ""), export)


def _export(extra: list[str]) -> str:
    done = subprocess.run(EXPORT + extra, cwd=ROOT, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"uv export failed: {done.stderr.strip()}")
    return strip_markers(done.stdout)


def _pip_audit(
    requirements: Path, extra: list[str], capture: bool
) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        "-m",
        "pip_audit",
        "--progress-spinner",
        "off",
        "--require-hashes",
        "--disable-pip",
        "-r",
        str(requirements),
        *extra,
    ]
    return subprocess.run(cmd, cwd=ROOT, capture_output=capture, text=True, check=False)


def _findings(payload: dict) -> list[str]:
    lines = []
    for dep in payload.get("dependencies", []):
        if "skip_reason" in dep:
            label = f"{dep['name']} {dep['version']}" if "version" in dep else dep["name"]
            lines.append(f"::warning::{label}: not audited ({dep['skip_reason']})")
        for vuln in dep.get("vulns", []):
            fixes = vuln.get("fix_versions") or []
            fixed = f"fixed in {', '.join(fixes)}" if fixes else "no fix yet"
            lines.append(f"::warning::{dep['name']} {dep['version']}: {vuln['id']} ({fixed})")
    return lines


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    report_all = "--report-all" in args
    try:
        ignores = (
            []
            if report_all
            else parse_ignores(IGNORE_FILE.read_text(encoding="utf-8"), date.today())
        )
        export = _export(["--all-extras", "--all-groups"] if report_all else [])
    except (ValueError, OSError, RuntimeError) as err:
        print(f"audit_lock: {err}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory() as tmp:
        requirements = Path(tmp) / "requirements.txt"
        requirements.write_text(export, encoding="utf-8")
        if not report_all:
            flags = ["--strict", *(f for advisory in ignores for f in ("--ignore-vuln", advisory))]
            return _pip_audit(requirements, flags, capture=False).returncode
        done = _pip_audit(requirements, ["--format", "json"], capture=True)

    try:
        payload = json.loads(done.stdout)
    except ValueError:
        payload = None
    if payload is None or done.returncode not in (0, 1):
        print(done.stderr.strip() or "pip-audit failed without output", file=sys.stderr)
        return done.returncode or 1
    for line in _findings(payload):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
