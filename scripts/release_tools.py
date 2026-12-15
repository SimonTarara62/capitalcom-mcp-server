"""Release tools: refuse a wrong tag, write release notes, hash-pin requirements, checksum files.

Usage:
  python3 scripts/release_tools.py check-tag TAG
  python3 scripts/release_tools.py notes VERSION
  python3 scripts/release_tools.py requirements --dist DIR
  python3 scripts/release_tools.py sums FILE...

Standard library only. The only subprocesses are ``git merge-base`` and ``uv export``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"^(\d+\.\d+\.\d+)(?:rc(\d+))?$")
PROJECT = "capitalcom-mcp"
EXPORT_COMMAND = [
    "uv", "export", "--frozen", "--no-emit-project", "--no-header", "--no-annotate",
    "--format", "requirements.txt",
]  # fmt: skip


def _parse(version: str) -> re.Match[str]:
    match = VERSION_RE.match(version)
    if not match:
        raise ValueError(f"unsupported version {version!r}: expected N.N.N or N.N.NrcN")
    return match


def base_version(version: str) -> str:
    return _parse(version).group(1)


def kind(version: str) -> str:
    return "candidate" if _parse(version).group(2) else "final"


def carriers(root: Path) -> dict[str, str]:
    """The version each file states, keyed by the label used in error messages."""
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    init = (root / "capital_mcp" / "__init__.py").read_text(encoding="utf-8")
    init_match = re.search(r'^__version__ = "([^"]+)"', init, re.MULTILINE)
    if not init_match:
        raise ValueError("no __version__ in capital_mcp/__init__.py")
    server = json.loads((root / "server.json").read_text(encoding="utf-8"))
    manifest = json.loads((root / "mcpb" / "manifest.json").read_text(encoding="utf-8"))
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    lock_versions = [p["version"] for p in lock.get("package", []) if p.get("name") == PROJECT]
    if len(lock_versions) != 1:
        raise ValueError(f"uv.lock must hold exactly one {PROJECT} package")
    return {
        "pyproject.toml": pyproject["project"]["version"],
        "capital_mcp/__init__.py": init_match.group(1),
        "server.json": server["version"],
        "server.json packages[0]": server["packages"][0]["version"],
        "mcpb/manifest.json": manifest["version"],
        "uv.lock": lock_versions[0],
    }


def check_tag(tag: str, root: Path, on_main: bool) -> str:
    if not tag.startswith("v"):
        raise ValueError(f"tag {tag!r} must start with 'v'")
    version = tag[1:]
    tag_kind = kind(version)
    differing = {name: have for name, have in carriers(root).items() if have != version}
    if differing:
        listed = ", ".join(f"{name} has {have}" for name, have in differing.items())
        raise ValueError(f"tag {tag} does not match: {listed}")
    if tag_kind == "final" and not on_main:
        raise ValueError(f"final tag {tag} must point at a commit on origin/main")
    return tag_kind


def release_notes(changelog: str, version: str) -> str:
    base = base_version(version)
    is_candidate = kind(version) == "candidate"
    body: list[str] | None = None
    for line in changelog.splitlines():
        if body is None:
            if line.startswith(f"## [{base}] - "):
                body = []
        elif line.startswith("## ["):
            break
        else:
            body.append(line)
    text = "\n".join(body).strip("\n") if body is not None else ""
    if not text.strip():
        raise ValueError(f"CHANGELOG.md has no notes for version {base}")
    if is_candidate:
        number = _parse(version).group(2)
        text = (
            f"Release candidate {number} of {base}, published to test the release pipeline. "
            f"Not for production use.\n\n{text}"
        )
    return text


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def requirements_with_project(export_text: str, version: str, dist: Path) -> str:
    wheel = dist / f"capitalcom_mcp-{version}-py3-none-any.whl"
    sdist = dist / f"capitalcom_mcp-{version}.tar.gz"
    for path in (wheel, sdist):
        if not path.is_file():
            raise ValueError(f"missing {path.name} in {dist}")
    entry = (
        f"{PROJECT}=={version} \\\n"
        f"    --hash=sha256:{_sha256(wheel)} \\\n"
        f"    --hash=sha256:{_sha256(sdist)}\n"
    )
    return export_text.rstrip("\n") + "\n" + entry


def sha256sums(files: list[Path]) -> str:
    return "".join(f"{_sha256(p)}  {p.name}\n" for p in sorted(files, key=lambda p: p.name))


def _on_main() -> bool:
    cmd = ["git", "merge-base", "--is-ancestor", "HEAD", "origin/main"]
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
    if result.returncode in (0, 1):
        return result.returncode == 0
    raise ValueError(f"git merge-base failed: {result.stderr.strip()}")


def _project_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-tag").add_argument("tag")
    sub.add_parser("notes").add_argument("version")
    sub.add_parser("requirements").add_argument("--dist", type=Path, required=True)
    sub.add_parser("sums").add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "check-tag":
            sys.stdout.write(check_tag(args.tag, ROOT, _on_main()) + "\n")
        elif args.command == "notes":
            changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
            sys.stdout.write(release_notes(changelog, args.version) + "\n")
        elif args.command == "requirements":
            export = subprocess.run(
                EXPORT_COMMAND, cwd=ROOT, capture_output=True, text=True, check=True
            ).stdout
            sys.stdout.write(requirements_with_project(export, _project_version(), args.dist))
        else:
            sys.stdout.write(sha256sums(args.files))
    except (ValueError, OSError, subprocess.CalledProcessError) as err:
        detail = err.stderr.strip() if isinstance(err, subprocess.CalledProcessError) else err
        print(f"error: {detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
