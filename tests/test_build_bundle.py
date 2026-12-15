"""Offline guards for scripts/build_bundle.py (the bundle is staged from the root lock)."""

import importlib.util
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("build_bundle", ROOT / "scripts" / "build_bundle.py")
assert _spec and _spec.loader
bb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bb)

EXPORT = """\
aiofile==3.14.0 \\
    --hash=sha256:aaaa \\
    --hash=sha256:bbbb
colorama==0.4.6 ; sys_platform == 'win32' \\
    --hash=sha256:cccc
# a comment
typing-extensions==4.15.0 \\
    --hash=sha256:dddd
"""


def _lock(*packages: tuple[str, str, list[str]]) -> str:
    out = ["version = 1", ""]
    for name, version, hashes in packages:
        out += ["[[package]]", f'name = "{name}"', f'version = "{version}"']
        if hashes:
            out += ["wheels = ["]
            out += [f'    {{ url = "https://x/{name}.whl", hash = "{h}" }},' for h in hashes]
            out += ["]"]
        out.append("")
    return "\n".join(out)


ROOT_LOCK = _lock(("alpha", "1.0", ["sha256:a1", "sha256:a2"]), ("beta", "2.0", ["sha256:b1"]))


def test_runtime_pins_reads_a_uv_export():
    assert bb.runtime_pins(EXPORT) == [
        "aiofile==3.14.0",
        "colorama==0.4.6",
        "typing-extensions==4.15.0",
    ]


def test_bundle_pyproject_has_root_dependencies_and_is_not_a_package():
    root_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    root = tomllib.loads(root_text)
    pins = ["aiofile==3.14.0", "typing-extensions==4.15.0"]
    data = tomllib.loads(bb.bundle_pyproject(root_text, pins))
    assert data["project"]["name"] == "capitalcom-mcp-bundle"
    assert data["project"]["version"] == "0.0.0"
    assert data["project"]["requires-python"] == root["project"]["requires-python"]
    assert data["project"]["dependencies"] == root["project"]["dependencies"]
    assert data["tool"]["uv"]["package"] is False
    assert data["tool"]["uv"]["constraint-dependencies"] == pins
    assert not any(d.startswith("capitalcom-mcp") for d in data["project"]["dependencies"])


def test_stage_files_layout(tmp_path):
    out = tmp_path / "bundle"
    bb.stage_files(ROOT, out, ["aiofile==3.14.0"])
    found = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    expected = {".mcpbignore", "README.md", "manifest.json", "pyproject.toml", "server.py"}
    expected.add(bb.STAGING_MARKER)
    expected |= {f"capital_mcp/{p.name}" for p in (ROOT / "capital_mcp").glob("*.py")}
    assert found == expected
    assert not any("__pycache__" in f or f.endswith(".pyc") for f in found)
    assert "uv.lock" not in found


def test_stage_files_twice_is_clean(tmp_path):
    out = tmp_path / "bundle"
    bb.stage_files(ROOT, out, ["aiofile==3.14.0"])
    (out / "stale.txt").write_text("x", encoding="utf-8")
    bb.stage_files(ROOT, out, ["aiofile==3.14.0"])
    assert not (out / "stale.txt").exists()


def test_stage_files_refuses_a_directory_it_did_not_stage(tmp_path):
    out = tmp_path / "bundle"
    out.mkdir()
    (out / "notes.txt").write_text("keep me", encoding="utf-8")
    try:
        bb.stage_files(ROOT, out, [])
    except bb.StagingRefused as refused:
        assert str(out) in str(refused) and "not a staging directory" in str(refused)
    else:
        raise AssertionError("a foreign directory was replaced")
    assert (out / "notes.txt").read_text(encoding="utf-8") == "keep me"
    assert sorted(p.name for p in out.iterdir()) == ["notes.txt"]


def test_stage_files_refuses_a_file_in_place_of_the_directory(tmp_path):
    out = tmp_path / "bundle"
    out.write_text("keep me", encoding="utf-8")
    try:
        bb.stage_files(ROOT, out, [])
    except bb.StagingRefused:
        pass
    else:
        raise AssertionError("a file was replaced")
    assert out.read_text(encoding="utf-8") == "keep me"


def test_stage_files_uses_an_empty_directory(tmp_path):
    out = tmp_path / "bundle"
    out.mkdir()
    bb.stage_files(ROOT, out, [])
    assert (out / "manifest.json").is_file() and (out / bb.STAGING_MARKER).is_file()


def test_the_staging_marker_is_not_packed():
    ignored = (ROOT / "mcpb" / ".mcpbignore").read_text(encoding="utf-8").split()
    assert bb.STAGING_MARKER in ignored


def test_main_reports_a_refused_directory(tmp_path, monkeypatch, capsys):
    out = tmp_path / "bundle"
    out.mkdir()
    (out / "notes.txt").write_text("keep me", encoding="utf-8")
    monkeypatch.setattr(bb, "_export", lambda: "aiofile==3.14.0 \\\n    --hash=sha256:aaaa\n")
    assert bb.main(["--out", str(out)]) == 2
    assert "not a staging directory" in capsys.readouterr().err
    assert (out / "notes.txt").exists()


def test_staged_package_is_byte_identical_to_the_source(tmp_path):
    out = tmp_path / "bundle"
    bb.stage_files(ROOT, out, [])
    for src in (ROOT / "capital_mcp").glob("*.py"):
        assert (out / "capital_mcp" / src.name).read_bytes() == src.read_bytes()


def test_check_subset_accepts_a_subset():
    stage = _lock(
        ("capitalcom-mcp-bundle", "0.0.0", []),
        ("alpha", "1.0", ["sha256:a1"]),
    )
    assert bb.check_subset(stage, ROOT_LOCK) == []


def test_check_subset_reports_a_version_missing_from_the_root_lock():
    stage = _lock(("alpha", "1.1", ["sha256:a1"]))
    problems = bb.check_subset(stage, ROOT_LOCK)
    assert len(problems) == 1 and "alpha" in problems[0] and "1.1" in problems[0]


def test_check_subset_reports_a_hash_missing_from_the_root_lock():
    stage = _lock(("alpha", "1.0", ["sha256:a1", "sha256:zz"]))
    problems = bb.check_subset(stage, ROOT_LOCK)
    assert len(problems) == 1 and "sha256:zz" in problems[0]


def test_check_subset_reports_the_server_package_itself():
    server = ("capitalcom-mcp", "0.9.1", ["sha256:s1"])
    problems = bb.check_subset(_lock(server), _lock(server))
    assert any("capitalcom-mcp" in p and "server" in p for p in problems)


def test_no_second_lock_is_tracked():
    assert not (ROOT / "mcpb" / "uv.lock").exists()
    assert not (ROOT / "mcpb" / "pyproject.toml").exists()
