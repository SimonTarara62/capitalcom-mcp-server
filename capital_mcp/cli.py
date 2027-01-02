"""Console entry point for the unofficial Capital.com MCP server.

Subcommands:
  run     — start the server (stdio default, or streamable-HTTP)
  doctor  — validate configuration + login WITHOUT printing secrets
  init    — interactive wizard that writes a 0600 credentials file
  setup   — print or write the MCP client configuration (--client)

run flags fall back to env: CAP_MCP_TRANSPORT, CAP_MCP_HOST, CAP_MCP_PORT.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_ENV_PATH = Path.home() / ".config" / "capital-mcp" / ".env"


# ---- small I/O seams (monkeypatched in tests) ----------------------------


def _prompt(label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    value = input(f"{label}{suffix}: ").strip()
    return value or (default or "")


def _prompt_secret(label: str) -> str:
    return getpass.getpass(f"{label}: ").strip()


def _apply_default_env_file() -> None:
    """Make the file written by `init` the default credentials file for this CLI.

    Precedence: CAP_ENV_FILE, then ./.env in the working directory, then the `init` file,
    then the SDK's own ~/.config/capital-cli/.env. Only sets CAP_ENV_FILE when nothing
    higher is present, so an explicit value (including the MCPB bundle's) is never touched.
    """
    if os.environ.get("CAP_ENV_FILE"):
        return
    if (Path.cwd() / ".env").exists():
        return
    if DEFAULT_ENV_PATH.is_file():
        os.environ["CAP_ENV_FILE"] = str(DEFAULT_ENV_PATH)


def _load_config():
    """Build the SDK config from env/.env/_CMD (raises on missing creds)."""
    from capital_cli.sdk import CapitalComConfig

    return CapitalComConfig.from_env()


def _try_login() -> dict:
    """Build the app, authenticate once, then close it. Returns the login result.

    A thin I/O seam (monkeypatched in tests), like _load_config / _prompt.
    """
    import asyncio

    from capital_mcp.context import get_app, reset_app

    async def _run() -> dict:
        app = get_app()
        try:
            return await app.session.login()
        finally:
            await app.__aexit__(None, None, None)
            reset_app()

    return asyncio.run(_run())


# ---- run -----------------------------------------------------------------


def cmd_run(args: argparse.Namespace) -> int:
    _apply_default_env_file()
    from capital_mcp.server import mcp

    transport = args.transport or os.environ.get("CAP_MCP_TRANSPORT") or "stdio"
    if transport == "stdio":
        mcp.run(transport="stdio")
        return 0
    host = args.host or os.environ.get("CAP_MCP_HOST") or DEFAULT_HOST
    port = int(args.port or os.environ.get("CAP_MCP_PORT") or DEFAULT_PORT)
    mcp.run(transport="http", host=host, port=port)
    return 0


# ---- doctor --------------------------------------------------------------


def _redact(value: str | None) -> str:
    if not value:
        return "(unset)"
    return value[:2] + "***" if len(value) > 2 else "***"


_LIMITS = (
    "cap_max_position_size", "cap_max_working_order_size",
    "cap_max_open_positions", "cap_max_orders_per_day",
)  # fmt: skip


def _limit_lines(cfg, width: int) -> list[str]:
    """One line per risk limit: its effective value and whether it is the CAP_ENV default."""
    limits = cfg.effective_limits
    return [
        f"  {name.removeprefix('cap_'):<{width}} = {limits[name]['value']} ({limits[name]['source']})"
        for name in _LIMITS
    ]


def cmd_doctor(args: argparse.Namespace) -> int:
    from capital_cli.core.errors import ConfigMissingError

    _apply_default_env_file()
    try:
        cfg = _load_config()
    except ConfigMissingError as exc:
        print(f"x No credentials configured: {exc}")
        print("  Fix: run `uvx capitalcom-mcp init` to write a 0600 .env, or set")
        print("       CAP_ENV_FILE / CAP_API_KEY / CAP_IDENTIFIER / CAP_API_PASSWORD")
        print("       (or the CAP_*_CMD secret-exec variants).")
        return 1
    except Exception as exc:  # noqa: BLE001 — report any config failure cleanly
        print(f"x Configuration error: {exc}")
        return 1
    print("Configuration loaded")
    print(f"  CAP_ENV          = {cfg.cap_env.value}")
    print(f"  CAP_API_KEY      = {_redact(cfg.cap_api_key)}")
    print(f"  CAP_IDENTIFIER   = {_redact(cfg.cap_identifier)}")
    print(f"  CAP_ALLOW_TRADING= {cfg.cap_allow_trading}")
    print(f"  CAP_ALLOWED_EPICS= {cfg.cap_allowed_epics or '(none)'}")
    print(f"  preview_reuse    = {cfg.cap_preview_reuse.value}")
    print(f"  base_url         = {cfg.base_url}")
    print("Risk limits (default = the CAP_ENV default; set = configured)")
    for line in _limit_lines(cfg, 22):
        print(line)
    if getattr(args, "login", False):
        try:
            result = _try_login()
        except Exception as exc:  # noqa: BLE001 — surface auth failure cleanly
            print(f"x Login failed: {exc}")
            return 1
        print(f"Login OK: {result}")
    return 0


# ---- config --------------------------------------------------------------


def _creds_source(env_file: str | None) -> str:
    cmd_vars = [
        v
        for v in ("CAP_API_KEY_CMD", "CAP_IDENTIFIER_CMD", "CAP_API_PASSWORD_CMD")
        if os.environ.get(v)
    ]
    if cmd_vars:
        return f"secret-exec ({', '.join(cmd_vars)})"
    if env_file:
        return "env file (CAP_ENV_FILE)"
    return "process environment"


def _print_config_view(cfg) -> None:
    print("Effective configuration (secrets redacted):")
    print(f"  CAP_ENV                = {cfg.cap_env.value}")
    print(f"  base_url               = {cfg.base_url}")
    print(f"  CAP_API_KEY            = {_redact(cfg.cap_api_key)}")
    print(f"  CAP_IDENTIFIER         = {_redact(cfg.cap_identifier)}")
    print(f"  CAP_ALLOW_TRADING      = {cfg.cap_allow_trading}")
    print(f"  CAP_ALLOWED_EPICS      = {cfg.cap_allowed_epics or '(none)'}")
    print(f"  CAP_WS_ENABLED         = {cfg.cap_ws_enabled}")
    print(f"  CAP_DRY_RUN            = {cfg.cap_dry_run}")
    print(f"  CAP_PREVIEW_REUSE      = {cfg.cap_preview_reuse.value}")
    for line in _limit_lines(cfg, 22):
        print(line)
    print(f"  require_confirm        = {cfg.cap_require_explicit_confirm}")
    env_file = os.environ.get("CAP_ENV_FILE")
    print(f"  credentials source     = {_creds_source(env_file)}")
    if env_file:
        print(f"  CAP_ENV_FILE           = {env_file}")


def cmd_config(args: argparse.Namespace) -> int:
    from capital_cli.core.errors import ConfigMissingError

    _apply_default_env_file()
    try:
        cfg = _load_config()
    except ConfigMissingError as exc:
        print(f"x No credentials configured: {exc}")
        print("  Run `uvx capitalcom-mcp init` (or set CAP_ENV_FILE / CAP_*_CMD), then re-run `config`.")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"x Configuration error: {exc}")
        return 1
    _print_config_view(cfg)
    return 0


# ---- init ----------------------------------------------------------------


def write_env_file(
    path: Path, *, env: str, api_key: str, identifier: str, api_password: str
) -> Path:
    """Write a 0600 .env with the four core settings.

    The file is created with owner-only permissions from the first byte (no window
    with default permissions); a new parent directory is created 0700, an existing
    one is left as it is.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    body = (
        f"CAP_ENV={env}\n"
        f"CAP_API_KEY={api_key}\n"
        f"CAP_IDENTIFIER={identifier}\n"
        f"CAP_API_PASSWORD={api_password}\n"
        "CAP_ALLOW_TRADING=false\n"
        "CAP_ALLOWED_EPICS=\n"
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    # A pre-existing file keeps its old mode through O_CREAT; tighten it (limited on Windows).
    path.chmod(0o600)
    return path


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path) if args.path else DEFAULT_ENV_PATH
    print("Capital.com MCP (unofficial) - credential setup")
    print("Get your API key at: Settings > API integrations (use a DEMO key first).\n")
    env = _prompt("Environment (demo/live)", "demo")
    api_key = _prompt_secret("CAP_API_KEY")
    identifier = _prompt("CAP_IDENTIFIER (login email)")
    api_password = _prompt_secret("CAP_API_PASSWORD (API key custom password)")
    written = write_env_file(
        target, env=env, api_key=api_key, identifier=identifier, api_password=api_password
    )
    print(f"\nWrote {written} (mode 0600)")
    print("\nNext, check it, then add the server to your MCP client (no secrets go into the client file):")
    print("  uvx capitalcom-mcp doctor")
    print("  uvx capitalcom-mcp setup --client <claude-desktop|claude-code|cursor|vscode>")
    if target != DEFAULT_ENV_PATH:
        print(f"  (add --env-file {written} since you chose a custom path)")
    return 0


# ---- setup ---------------------------------------------------------------


def _print_install_links(client: str, args: argparse.Namespace) -> int:
    from capital_mcp import __version__, client_setup

    if client not in ("cursor", "vscode"):
        print(
            "--link is only available for --client cursor or vscode.",
            file=sys.stderr,
        )
        return 2
    # No env block: a public link cannot carry this machine's credentials path.
    entry = client_setup.server_entry(client, version=__version__, pin=not args.no_pin)
    if client == "cursor":
        print(client_setup.cursor_link(entry))
    else:
        print(client_setup.vscode_link(entry, web=True))
    where = "your VS Code user profile" if client == "vscode" else "Cursor"
    print(
        f"\nThe link adds the server to {where}; credentials are read from the `init` file "
        "by default. If you have not created it yet, run `uvx capitalcom-mcp init` first."
    )
    return 0


def _print_credentials_line(env_path: Path, args: argparse.Namespace) -> None:
    if env_path.is_file():
        print(f"\nCredentials: this entry reads {env_path} (found).")
    else:
        init_cmd = (
            "uvx capitalcom-mcp init"
            if args.env_file is None
            else f"uvx capitalcom-mcp init --path {shlex.quote(str(env_path))}"
        )
        print(f"\nCredentials: this entry reads {env_path}; run `{init_cmd}` to create it.")


def cmd_setup(args: argparse.Namespace) -> int:
    from capital_mcp import __version__, client_setup

    client = args.client
    if client == "claude-code" and args.write:
        print(
            "Claude Code is configured with a command, not a file: run "
            "`uvx capitalcom-mcp setup --client claude-code` (without --write) "
            "and execute the command it prints.",
            file=sys.stderr,
        )
        return 2
    if args.link:
        return _print_install_links(client, args)
    if args.env_file is not None:
        env_path = Path(args.env_file).expanduser().resolve()
    else:
        env_path = DEFAULT_ENV_PATH
    env_file = str(env_path)
    entry = client_setup.server_entry(
        client, version=__version__, pin=not args.no_pin, env_file=env_file
    )
    path: Path | None
    if args.config_path:
        path = Path(args.config_path).expanduser()
    else:
        path = client_setup.default_config_path(
            client, platform=sys.platform, home=Path.home(), env=os.environ, cwd=Path.cwd()
        )
    if args.write:
        if path is None:  # unreachable: claude-code with --write returned above
            raise RuntimeError("setup: no config path for a file-based client")
        try:
            backup = client_setup.merge_into_file(
                path, client, entry, force=args.force, now=datetime.now()
            )
        except client_setup.SetupError as exc:
            print(f"x {exc}", file=sys.stderr)
            return 1
        print(f"Wrote {path}")
        if client == "vscode" and not args.config_path:
            print(f"This is the VS Code workspace config for {Path.cwd()}.")
        if backup:
            print(f"Backup of the previous file: {backup}")
        print("Restart the client to load it.")
        _print_credentials_line(env_path, args)
        return 0
    if client == "claude-code":
        print("Run this command to add the server to Claude Code:\n")
        print(client_setup.claude_code_command(entry))
        if sys.platform == "win32":
            print("\nNote: the quoting above is for POSIX shells and PowerShell (not cmd.exe).")
    else:
        if path is None:  # unreachable: only claude-code has no config path
            raise RuntimeError("setup: no config path for a file-based client")
        if client == "vscode" and not args.config_path:
            print(
                f"VS Code workspace config for {Path.cwd()} "
                "(run this from your project folder).\n"
            )
        document = json.dumps(client_setup.config_document(client, entry), indent=2)
        if path.is_file():
            print(f"Merge the `capitalcom` entry into {path} (or use --write):\n")
            # Only the top key and our entry, not a whole new file.
            print("\n".join(line[2:] for line in document.splitlines()[1:-1]))
        else:
            print(f"Create {path} with this content (or use --write):\n")
            print(document)
    _print_credentials_line(env_path, args)
    return 0


# ---- parser / main -------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="capitalcom-mcp", description="Unofficial Capital.com MCP server")
    from capital_mcp import __version__

    parser.add_argument("--version", action="version", version=f"capitalcom-mcp {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="start the server")
    p_run.add_argument("--transport", choices=["stdio", "http"], default=None)
    p_run.add_argument("--host", default=None)
    p_run.add_argument("--port", default=None)
    p_run.set_defaults(func=cmd_run)

    p_doctor = sub.add_parser("doctor", help="validate config + credentials")
    p_doctor.add_argument(
        "--login", action="store_true", help="also test authentication against the API"
    )
    p_doctor.set_defaults(func=cmd_doctor)

    p_config = sub.add_parser("config", help="show the effective config (redacted, no network)")
    p_config.set_defaults(func=cmd_config)

    p_init = sub.add_parser("init", help="interactive credential setup")
    p_init.add_argument("--path", default=None, help="env-file path (default ~/.config/capital-mcp/.env)")
    p_init.set_defaults(func=cmd_init)

    from capital_mcp.client_setup import CLIENTS

    p_setup = sub.add_parser("setup", help="print or write the MCP client configuration")
    p_setup.add_argument("--client", required=True, choices=CLIENTS)
    p_setup.add_argument("--write", action="store_true", help="write the file (default: print)")
    p_setup.add_argument("--force", action="store_true", help="replace an existing entry")
    p_setup.add_argument("--no-pin", action="store_true", help="do not pin the package version")
    p_setup.add_argument(
        "--link", action="store_true", help="print a one-click install link (cursor, vscode)"
    )
    p_setup.add_argument("--env-file", default=None, help="path for CAP_ENV_FILE in the entry")
    p_setup.add_argument("--config-path", default=None, help="client config file to use")
    p_setup.set_defaults(func=cmd_setup)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        # Bare `capitalcom-mcp` -> run with stdio so client launchers work.
        args = parser.parse_args(["run"])
    return args.func(args) or 0
