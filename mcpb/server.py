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

A form problem (a value that does not parse, an environment other than demo or live, trading
on with no markets, an unusable state directory) does not stop the server, because a client then
shows only "connection closed". The server starts in a safe setup instead (the form's
environment when it is demo or live, otherwise demo; trading off, no markets,
streaming off, no limits, no credentials) with CAPITALCOM_MCP_BUNDLE_ERROR set to the problem:
every tool call then fails with CONFIG_INVALID and that text, and nothing reaches the broker.
Only this script sets that variable; it is cleared on entry like the CAP_* names.
"""

import atexit
import math
import os
import re
import sys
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
_MARKER = "CAPITALCOM_MCP_BUNDLE"  # not a CAP_* name: tells the server to name form fields
_ERROR = "CAPITALCOM_MCP_BUNDLE_ERROR"  # set only below, only on a form problem
_WHOLE = re.compile(r"[0-9]+", re.ASCII)
_DECIMAL = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", re.ASCII)


class _FormProblem(Exception):
    """A form value the bundle cannot use; its text names the field, never the raw value."""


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
        raise _FormProblem(f'Bundle setting "{title}" must be a positive {kind}.')
    return text


_FOLDER_ADVICE = "Fix the folder, then restart the extension."  # not fixed in the form


def _state_file() -> str:
    directory = Path.home() / ".config" / "capital-mcp"
    if directory.is_symlink():
        raise _FormProblem(
            f"The bundle state directory {directory} is a symbolic link; refusing it. "
            + _FOLDER_ADVICE
        )
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
    except OSError as exc:
        reason = str(exc).rstrip(".")
        raise _FormProblem(
            f"Cannot create the bundle state directory {directory}: {reason}. {_FOLDER_ADVICE}"
        ) from exc
    return str(directory / "bundle-state.json")


def _environment(form) -> str:
    """demo or live (trimmed, any case); blank is demo. Anything else is a form problem."""
    value = _text(form, "CAP_MCPB_ENV", "demo").lower()
    if value not in ("demo", "live"):
        raise _FormProblem('"Environment" must be demo or live.')  # the raw value is not echoed
    return value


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


def _form_settings(form) -> dict[str, str]:
    """The SDK variables for this form, all or nothing: _FormProblem on the first bad value."""
    settings = {"CAP_ENV": _environment(form)}
    settings.update(
        ("CAP_" + name, _text(form, "CAP_MCPB_" + name, ""))
        for name in ("API_KEY", "IDENTIFIER", "API_PASSWORD")
    )
    trading = _text(form, "CAP_MCPB_ALLOW_TRADING", "").lower() == "true"  # else stays off
    settings["CAP_ALLOW_TRADING"] = "true" if trading else "false"
    settings["CAP_ALLOWED_EPICS"] = _text(form, "CAP_MCPB_ALLOWED_EPICS", "")
    streaming_off = _text(form, "CAP_MCPB_WS_ENABLED", "") == "false"
    settings["CAP_WS_ENABLED"] = "false" if streaming_off else "true"
    for name, title, whole in (
        ("MAX_ORDERS_PER_DAY", "Max orders per day", True),
        ("MAX_OPEN_POSITIONS", "Max open positions", True),
    ):
        if not _blank(form["CAP_MCPB_" + name]):
            settings["CAP_" + name] = _positive(form["CAP_MCPB_" + name], title, whole)
    if not _blank(form["CAP_MCPB_MAX_ORDER_SIZE"]):
        size = _positive(form["CAP_MCPB_MAX_ORDER_SIZE"], "Max order size", False)
        settings["CAP_MAX_POSITION_SIZE"] = settings["CAP_MAX_WORKING_ORDER_SIZE"] = size
    if not _blank(form["CAP_MCPB_DEFAULT_ACCOUNT_ID"]):
        settings["CAP_DEFAULT_ACCOUNT_ID"] = form["CAP_MCPB_DEFAULT_ACCOUNT_ID"].strip()
    if trading and not [e for e in settings["CAP_ALLOWED_EPICS"].split(",") if e.strip()]:
        raise _FormProblem(
            '"Allow trading" is on but "Allowed EPICs" is empty. '
            "Add the markets you want to trade, or ALL."
        )
    settings["CAPCTL_STATE_FILE"] = _state_file()
    return settings


def _safe_settings(empty_env_file: str) -> dict[str, str]:
    """Everything off: what the SDK names hold while the bundle reports a form problem."""
    return {
        "CAP_API_KEY": "", "CAP_IDENTIFIER": "", "CAP_API_PASSWORD": "",
        "CAP_ALLOW_TRADING": "false", "CAP_ALLOWED_EPICS": "", "CAP_WS_ENABLED": "false",
        # Never created: nothing reaches the SDK in this mode. Not the SDK default path.
        "CAPCTL_STATE_FILE": str(Path(empty_env_file).with_suffix(".state.json")),
    }  # fmt: skip


def prepare_environment(env=os.environ) -> None:
    """Fill every bundle setting with a safe value and cut the SDK off from ambient settings."""
    form = {name: env.get(name) for name in _FORM_VARIABLES}
    for name in [n for n in env if n.startswith(("CAP_", "CAPCTL_"))]:
        del env[name]  # only what the bundle sets below may remain
    env.pop(_ERROR, None)  # never inherited: only a form problem found below sets it
    env["CAP_ENV"] = "demo"  # until the form's value is known to be demo or live
    _remove_stale_temp_files()
    handle, empty_env_file = tempfile.mkstemp(prefix=_TEMP_PREFIX, suffix=".env")
    os.close(handle)
    atexit.register(os.unlink, empty_env_file)
    try:
        settings = _form_settings(form)
    except _FormProblem as problem:
        settings = _safe_settings(empty_env_file)
        try:
            settings["CAP_ENV"] = _environment(form)  # the form's environment, if it is valid
        except _FormProblem:
            pass  # an unusable environment stays demo
        env[_ERROR] = str(problem)
        print(str(problem), file=sys.stderr)  # also in the client's log for this extension
    env.update(settings)
    env[_MARKER] = "1"
    env["CAP_ENV_FILE"] = empty_env_file


def main() -> int:
    prepare_environment()
    from capital_mcp.cli import main as run_cli

    return run_cli(["run", "--transport", "stdio"])


if __name__ == "__main__":
    raise SystemExit(main())
