"""MCPB entry point: tidy the environment the client passes in, then run the stdio server."""

import os

NAMES = (
    "CAP_API_KEY", "CAP_IDENTIFIER", "CAP_API_PASSWORD",
    "CAP_ENV", "CAP_ALLOW_TRADING", "CAP_ALLOWED_EPICS",
)  # fmt: skip


def clean_environment(env=os.environ) -> None:
    """Drop empty or unexpanded `${user_config.*}` values; normalise the trading flag."""
    for name in NAMES:
        value = env.get(name)
        if value is not None and (not value.strip() or value.strip().startswith("${user_config.")):
            del env[name]
    if "CAP_ALLOW_TRADING" in env:
        env["CAP_ALLOW_TRADING"] = env["CAP_ALLOW_TRADING"].strip().lower()


def main() -> int:
    clean_environment()
    from capital_mcp.cli import main as run_cli

    return run_cli(["run", "--transport", "stdio"])


if __name__ == "__main__":
    raise SystemExit(main())
