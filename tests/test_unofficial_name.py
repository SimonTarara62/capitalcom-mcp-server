"""Every place that shows this server's name says it is unofficial.

A registry listing, the README, the wiki and the command line show the name before anything
else. Without the word there, the project can be taken for Capital.com's own.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "Capital.com MCP (unofficial)"


def _first_heading(path: str) -> str:
    for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    raise AssertionError(f"{path} has no heading")


def test_the_registry_title_is_the_unofficial_name():
    data = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert data["title"] == NAME
    assert "unofficial" in data["description"].lower()


def test_the_registry_title_the_bundle_and_the_server_share_one_name():
    from capital_mcp.server import mcp

    manifest = json.loads((ROOT / "mcpb" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["display_name"] == NAME
    assert mcp.name == NAME


def test_the_readme_and_the_wiki_home_page_are_headed_with_the_unofficial_name():
    assert _first_heading("README.md") == NAME
    assert _first_heading("wiki/Home.md") == NAME


def test_the_command_line_help_says_unofficial(capsys):
    import pytest

    from capital_mcp import cli

    with pytest.raises(SystemExit):
        cli.main(["--help"])
    first = capsys.readouterr().out.split("\n\n")[1]
    assert "unofficial" in first.lower()


def test_the_package_description_says_unofficial():
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "unofficial" in project["description"].lower()
