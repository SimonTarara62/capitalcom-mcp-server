"""Every place that shows this server's name says it is unofficial.

A registry listing, the README, the wiki and the command line show the name before anything
else. Without the word there, the project can be taken for Capital.com's own.
"""

import json
from pathlib import Path

import pytest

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
    from capital_mcp import cli

    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "Unofficial Capital.com MCP server" in capsys.readouterr().out


def test_the_package_description_says_unofficial():
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "unofficial" in project["description"].lower()


def test_no_source_or_project_file_shows_the_bare_name():
    """Wherever the name stands alone (a banner, a prompt footer, a template), it is the
    unofficial one. Sentences that describe the project say "unofficial" in their own words."""
    bare = []
    paths = [
        *sorted((ROOT / "capital_mcp").glob("*.py")),
        *sorted((ROOT / ".github" / "ISSUE_TEMPLATE").glob("*.yml")),
        ROOT / "CONTRIBUTING.md",
        ROOT / ".env.example",
    ]
    for path in paths:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            rest = line.replace(NAME, "").replace("nofficial Capital.com MCP", "")
            if "Capital.com MCP" in rest:
                bare.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert bare == []


def test_the_instructions_sent_to_clients_start_with_unofficial():
    from capital_mcp.server import INSTRUCTIONS

    assert INSTRUCTIONS.startswith("Unofficial Capital.com ")


@pytest.mark.asyncio
async def test_the_account_descriptions_no_longer_promise_a_fall_back(client):
    tools = {tool.name: tool.description for tool in await client.list_tools()}
    for name in ("cap_session_switch_account", "cap_session_login"):
        assert "falls back" not in tools[name]
        assert "default account returns" not in tools[name]
        assert "renewed" in tools[name]
