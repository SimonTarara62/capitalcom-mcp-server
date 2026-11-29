"""MCPB entry point: make the environment safe and self-contained, then run the stdio server.

The bundle takes its settings only from the client's own prompt. Safety variables are never
deleted (a missing value would let the SDK fall back to ./.env or ~/.config/capital-cli/.env);
they are set to safe values, and CAP_ENV_FILE points at an empty file so no ambient env file
is read. Credential helper commands (CAP_*_CMD) are removed for the same reason.
"""

import atexit
import os
import tempfile


def _blank(value: str | None) -> bool:
    return value is None or not value.strip() or value.strip().startswith("${user_config.")


def _text(env, name: str, default: str) -> str:
    return default if _blank(env.get(name)) else env[name].strip()


def prepare_environment(env=os.environ) -> None:
    """Fill every bundle setting with a safe value and cut the SDK off from ambient env files."""
    for name in ("CAP_API_KEY", "CAP_IDENTIFIER", "CAP_API_PASSWORD"):
        env[name] = _text(env, name, "")
        env.pop(name + "_CMD", None)
    env["CAP_ENV"] = _text(env, "CAP_ENV", "demo").lower()
    trading = _text(env, "CAP_ALLOW_TRADING", "").lower() == "true"  # anything else stays off
    env["CAP_ALLOW_TRADING"] = "true" if trading else "false"
    env["CAP_ALLOWED_EPICS"] = _text(env, "CAP_ALLOWED_EPICS", "")
    handle, empty_env_file = tempfile.mkstemp(prefix="capitalcom-mcp-empty-", suffix=".env")
    os.close(handle)
    atexit.register(os.unlink, empty_env_file)
    env["CAP_ENV_FILE"] = empty_env_file


def main() -> int:
    prepare_environment()
    from capital_mcp.cli import main as run_cli

    return run_cli(["run", "--transport", "stdio"])


if __name__ == "__main__":
    raise SystemExit(main())
