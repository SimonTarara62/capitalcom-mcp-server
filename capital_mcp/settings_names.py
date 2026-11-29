"""Every ``CAP_*`` setting name: the SDK config's plus those the MCP layer reads itself.

One place collects them so the frozen snapshot test and the wiki generator
cannot drift apart.
"""

from __future__ import annotations

# Read directly by this package (cli.py), not by the SDK config model.
MCP_SETTING_NAMES: tuple[str, ...] = (
    "CAP_ENV_FILE",
    "CAP_MCP_TRANSPORT",
    "CAP_MCP_HOST",
    "CAP_MCP_PORT",
    "CAP_API_KEY_CMD",
    "CAP_IDENTIFIER_CMD",
    "CAP_API_PASSWORD_CMD",
)


def sdk_setting_names() -> list[str]:
    """Env-var names of the SDK config fields, in declaration order."""
    from capital_cli.sdk import CapitalComConfig

    return [name.upper() for name in CapitalComConfig.model_fields]


def all_setting_names() -> list[str]:
    """SDK names followed by the MCP-layer names, without duplicates."""
    names = sdk_setting_names()
    names += [n for n in MCP_SETTING_NAMES if n not in names]
    return names
