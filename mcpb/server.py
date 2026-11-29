"""MCPB entry point: make the environment safe and self-contained, then run the stdio server.

The bundle takes its settings only from the client's own install form. The form values arrive
under bundle-only names (CAP_MCPB_*), which no other tool uses. prepare_environment reads only
those names, then discards EVERY CAP_* / CAPCTL_* variable (the carriers included), so anything
found under an SDK name on entry is ambient by definition and is never used, even when the
client leaves a form key out. It then sets the SDK names from the parsed form values: safety
variables always get a safe value (never deleted: a missing value would let the SDK fall back to
./.env or ~/.config/capital-cli/.env), CAP_ENV_FILE points at an empty file so no ambient env
file is read, and credential helper commands (CAP_*_CMD) are gone with the rest. The SDK state
file is the bundle's own private file, never the SDK default shared with other tools.
"""

import atexit
import math
import os
import re
import tempfile
import time
from pathlib import Path

_TEMP_PREFIX = "capitalcom-mcp-bundle-"
_FORM_VARIABLES = (
    "CAP_MCPB_API_KEY", "CAP_MCPB_IDENTIFIER", "CAP_MCPB_API_PASSWORD", "CAP_MCPB_ENV",
    "CAP_MCPB_ALLOW_TRADING", "CAP_MCPB_ALLOWED_EPICS", "CAP_MCPB_WS_ENABLED",
    "CAP_MCPB_MAX_ORDERS_PER_DAY", "CAP_MCPB_MAX_ORDER_SIZE", "CAP_MCPB_MAX_OPEN_POSITIONS",
    "CAP_MCPB_DEFAULT_ACCOUNT_ID",
)  # fmt: skip
_WHOLE = re.compile(r"[0-9]+", re.ASCII)
_DECIMAL = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", re.ASCII)


def _blank(value: str | None) -> bool:
    return value is None or not value.strip() or value.strip().startswith("${user_config.")


def _text(env, name: str, default: str) -> str:
    return default if _blank(env.get(name)) else env[name].strip()


def _positive(value: str, title: str, whole: bool) -> str:
    """Return the trimmed value if it is a positive finite number (integer if `whole`)."""
    text = value.strip()
    try:
        if whole:
            ok = _WHOLE.fullmatch(text) is not None and int(text) > 0
        else:
            ok = _DECIMAL.fullmatch(text) is not None and 0 < float(text) < math.inf
    except (ValueError, OverflowError):
        ok = False
    if not ok:
        kind = "whole number" if whole else "number"  # the raw value is never echoed
        raise SystemExit(f'Bundle setting "{title}" must be a positive {kind}.')
    return text


def _state_file() -> str:
    directory = Path.home() / ".config" / "capital-mcp"
    if directory.is_symlink():
        raise SystemExit(f"The bundle state directory {directory} is a symbolic link; refusing it.")
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
    except OSError as exc:
        raise SystemExit(f"Cannot create the bundle state directory {directory}: {exc}") from exc
    return str(directory / "bundle-state.json")


def _remove_stale_temp_files(max_age_s: float = 86400) -> None:
    """Delete this bundle's own empty env files left behind by an earlier run killed by SIGTERM."""
    try:
        cutoff = time.time() - max_age_s
        for path in Path(tempfile.gettempdir()).glob(_TEMP_PREFIX + "*.env"):
            try:
                if path.is_file() and not path.is_symlink() and path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass
    except OSError:
        pass


def prepare_environment(env=os.environ) -> None:
    """Fill every bundle setting with a safe value and cut the SDK off from ambient settings."""
    form = {name: env.get(name) for name in _FORM_VARIABLES}
    for name in [n for n in env if n.startswith(("CAP_", "CAPCTL_"))]:
        del env[name]  # only what the bundle sets below may remain
    for name in ("API_KEY", "IDENTIFIER", "API_PASSWORD"):
        env["CAP_" + name] = _text(form, "CAP_MCPB_" + name, "")
    env["CAP_ENV"] = _text(form, "CAP_MCPB_ENV", "demo").lower()
    trading = _text(form, "CAP_MCPB_ALLOW_TRADING", "").lower() == "true"  # else stays off
    env["CAP_ALLOW_TRADING"] = "true" if trading else "false"
    env["CAP_ALLOWED_EPICS"] = _text(form, "CAP_MCPB_ALLOWED_EPICS", "")
    streaming_off = _text(form, "CAP_MCPB_WS_ENABLED", "") == "false"
    env["CAP_WS_ENABLED"] = "false" if streaming_off else "true"
    for name, title, whole in (
        ("MAX_ORDERS_PER_DAY", "Max orders per day", True),
        ("MAX_OPEN_POSITIONS", "Max open positions", True),
    ):
        if not _blank(form["CAP_MCPB_" + name]):
            env["CAP_" + name] = _positive(form["CAP_MCPB_" + name], title, whole)
    if not _blank(form["CAP_MCPB_MAX_ORDER_SIZE"]):
        size = _positive(form["CAP_MCPB_MAX_ORDER_SIZE"], "Max order size", False)
        env["CAP_MAX_POSITION_SIZE"] = env["CAP_MAX_WORKING_ORDER_SIZE"] = size
    if not _blank(form["CAP_MCPB_DEFAULT_ACCOUNT_ID"]):
        env["CAP_DEFAULT_ACCOUNT_ID"] = form["CAP_MCPB_DEFAULT_ACCOUNT_ID"].strip()
    env["CAPCTL_STATE_FILE"] = _state_file()
    env["CAPITALCOM_MCP_BUNDLE"] = "1"  # not a CAP_* name: tells the server to name form fields
    _remove_stale_temp_files()
    handle, empty_env_file = tempfile.mkstemp(prefix=_TEMP_PREFIX, suffix=".env")
    os.close(handle)
    atexit.register(os.unlink, empty_env_file)
    env["CAP_ENV_FILE"] = empty_env_file


def main() -> int:
    prepare_environment()
    from capital_mcp.cli import main as run_cli

    return run_cli(["run", "--transport", "stdio"])


if __name__ == "__main__":
    raise SystemExit(main())
