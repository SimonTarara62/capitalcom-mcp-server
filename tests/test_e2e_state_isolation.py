"""Offline guards: tests never spend (or write to) a user's real SDK state file."""

import os
from pathlib import Path

E2E_CONFTEST = (Path(__file__).resolve().parent / "e2e" / "conftest.py").read_text(
    encoding="utf-8"
)


def test_e2e_conftest_uses_a_private_session_state_file():
    assert "CAPCTL_STATE_FILE" in E2E_CONFTEST
    assert 'scope="session"' in E2E_CONFTEST
    assert "tmp_path_factory" in E2E_CONFTEST
    assert "reset_state_store" in E2E_CONFTEST


def test_offline_tests_get_a_private_state_file(tmp_path_factory):
    from capital_cli.core.state import get_state_store

    path = os.environ["CAPCTL_STATE_FILE"]
    assert path and Path(path).name == "state.json"
    assert Path.home() not in Path(path).parents
    assert str(get_state_store().path) == path
