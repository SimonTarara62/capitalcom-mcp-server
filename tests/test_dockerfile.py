"""Offline guard: the Docker image is built from the lock and runs as a fixed non-root user."""

import re
from pathlib import Path

DOCKERFILE = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
LINES = [line.strip() for line in DOCKERFILE.splitlines()]


def test_base_image_is_pinned_by_digest():
    froms = [line for line in LINES if line.startswith("FROM ")]
    assert froms
    for line in froms:
        assert re.search(r"@sha256:[0-9a-f]{64}$", line), line


def test_installs_only_from_hash_pinned_files_and_the_lock():
    assert "pip install --require-hashes -r ci/requirements-uv.txt" in DOCKERFILE
    assert "uv sync --locked" in DOCKERFILE
    assert "pip install ." not in DOCKERFILE
    assert "--upgrade" not in DOCKERFILE


def test_runs_as_a_fixed_non_root_user_with_a_home():
    assert "USER app" in LINES
    assert "HOME=/home/app" in DOCKERFILE
    assert "--uid 10001" in DOCKERFILE
    install = max(i for i, line in enumerate(LINES) if "uv sync" in line or "pip install" in line)
    assert LINES.index("USER app") > install


def test_entrypoint_and_default_command_are_unchanged():
    assert 'ENTRYPOINT ["capitalcom-mcp"]' in LINES
    assert 'CMD ["run", "--transport", "stdio"]' in LINES


def test_the_sync_step_compiles_bytecode():
    # The image runs as a user that cannot write to /app/.venv, so bytecode is compiled at build.
    joined = DOCKERFILE.replace("\\\n", " ")
    sync = [ln for ln in joined.splitlines() if "uv sync" in ln and ln.startswith("RUN ")]
    assert len(sync) == 1
    assert re.search(r"\bUV_COMPILE_BYTECODE=1\b", sync[0]), sync[0]
