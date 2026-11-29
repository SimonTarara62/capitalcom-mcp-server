"""Build and (carefully) write MCP client configuration for this server.

Plain module of small functions. Nothing here ever puts a secret into a
client config: credentials reach the server through the ``.env`` file written
by ``capitalcom-mcp init`` (referenced by ``CAP_ENV_FILE``) or ``CAP_*_CMD``.

Writing an existing user file is the risky part, so ``merge_into_file`` refuses
on any doubt (unparseable, odd shape, duplicate keys, BOM, existing entry
without ``force``) and leaves the file untouched.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
import shutil
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

CLIENTS: tuple[str, ...] = ("claude-desktop", "claude-code", "cursor", "vscode")
SERVER_KEY = "capitalcom"
PACKAGE = "capitalcom-mcp"


class SetupError(Exception):
    """A refusal to write; the message is shown to the user as-is."""


def _top_key(client: str) -> str:
    if client not in CLIENTS:
        raise SetupError(f"unknown client {client!r}; choose one of: {', '.join(CLIENTS)}")
    return "servers" if client == "vscode" else "mcpServers"


def server_entry(
    client: str, *, version: str, pin: bool = True, env_file: str | None = None
) -> dict[str, Any]:
    _top_key(client)
    spec = f"{PACKAGE}=={version}" if pin else PACKAGE
    entry: dict[str, Any] = {}
    if client == "vscode":
        entry["type"] = "stdio"
    entry["command"] = "uvx"
    entry["args"] = [spec, "run", "--transport", "stdio"]
    if env_file is not None:
        entry["env"] = {"CAP_ENV_FILE": env_file}
    return entry


def config_document(client: str, entry: dict[str, Any]) -> dict[str, Any]:
    return {_top_key(client): {SERVER_KEY: entry}}


def default_config_path(
    client: str, *, platform: str, home: Path, env: Mapping[str, str], cwd: Path
) -> Path | None:
    _top_key(client)
    if client == "claude-code":
        return None
    if client == "cursor":
        return home / ".cursor" / "mcp.json"
    if client == "vscode":
        return cwd / ".vscode" / "mcp.json"
    name = "claude_desktop_config.json"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / name
    if platform == "win32":
        appdata = env.get("APPDATA")
        base = Path(appdata) if appdata else home / "AppData" / "Roaming"
        return base / "Claude" / name
    return home / ".config" / "Claude" / name


def claude_code_command(entry: dict[str, Any]) -> str:
    payload = json.dumps(entry, separators=(",", ":"), ensure_ascii=False)
    return f"claude mcp add-json {SERVER_KEY} {shlex.quote(payload)} --scope user"


def cursor_link(entry: dict[str, Any]) -> str:
    """Cursor deeplink that adds ``entry`` (no secrets: callers pass the env-less entry)."""
    payload = json.dumps(entry, separators=(",", ":"), ensure_ascii=False)
    config = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    return (
        "cursor://anysphere.cursor-deeplink/mcp/install"
        f"?name={SERVER_KEY}&config={quote(config, safe='')}"
    )


def vscode_link(entry: dict[str, Any], *, web: bool = False) -> str:
    """VS Code install URL; ``web=True`` wraps it for use on web pages."""
    payload = json.dumps({"name": SERVER_KEY, **entry}, separators=(",", ":"), ensure_ascii=False)
    link = f"vscode:mcp/install?{quote(payload, safe='')}"
    return f"https://vscode.dev/redirect?url={quote(link, safe='')}" if web else link


def decode_link(link: str) -> dict[str, Any]:
    """Inverse of ``cursor_link`` / ``vscode_link``: the JSON the link carries.

    Cursor links return the entry; VS Code links return ``{"name": ..., **entry}``.
    """
    if link.startswith("https://vscode.dev/redirect"):
        inner = parse_qs(urlsplit(link).query)["url"][0]
        return decode_link(inner)
    if link.startswith("cursor://"):
        config = parse_qs(urlsplit(link).query)["config"][0]
        return json.loads(base64.b64decode(config).decode("utf-8"))
    if link.startswith("vscode:mcp/install?"):
        return json.loads(unquote(link.split("?", 1)[1]))
    raise SetupError(f"not an install link: {link!r}")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _reject_constant(name: str) -> Any:
    raise ValueError(f"unsupported constant {name}")


def _load_existing(path: Path, raw: bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SetupError(f"cannot read {path} ({exc}); file left untouched") from exc
    if text.startswith("﻿"):
        raise SetupError(
            f"{path} starts with a UTF-8 byte-order mark; not touching it. "
            "Remove the BOM or edit the file by hand."
        )
    try:
        doc = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except RecursionError as exc:
        raise SetupError(f"{path} is nested too deeply to read safely; not touching it.") from exc
    except ValueError as exc:
        raise SetupError(
            f"{path} is not plain valid JSON ({exc}); not touching it. "
            "Fix it or add the entry by hand (run without --write to print it)."
        ) from exc
    if not isinstance(doc, dict):
        raise SetupError(f"{path}: top-level value is not a JSON object; not touching it.")
    return doc


def _atomic_write(
    path: Path, data: bytes, mode: int | None, seen: os.stat_result | None
) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            tmp.chmod(mode)
        if seen is not None:
            now_stat = path.stat()
            if now_stat.st_size != seen.st_size or now_stat.st_mtime_ns != seen.st_mtime_ns:
                raise SetupError(f"{path} changed while it was being updated; not touching it.")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def merge_into_file(
    path: Path, client: str, entry: dict[str, Any], *, force: bool, now: datetime
) -> Path | None:
    """Add the ``capitalcom`` entry to ``path``; return the backup path (None if new)."""
    key = _top_key(client)
    if client == "claude-code":
        raise SetupError("Claude Code is configured with a command, not a file.")
    path = Path(path)
    if path.is_symlink() and not path.exists():
        raise SetupError(f"{path} is a symlink and the symlink target does not exist; not creating it.")
    if path.is_symlink() or path.exists():
        path = path.resolve()
    if path.exists() and not path.is_file():
        raise SetupError(f"{path} is not a regular file; not touching it.")

    backup: Path | None = None
    mode: int | None = None
    seen: os.stat_result | None = None
    raw = b""
    if path.exists():
        try:
            seen = path.stat()
            raw = path.read_bytes()
        except OSError as exc:
            raise SetupError(f"cannot read {path} ({exc}); file left untouched") from exc
        doc = _load_existing(path, raw)
        servers = doc.get(key)
        if key in doc and not isinstance(servers, dict):
            raise SetupError(f"{path}: {key!r} is not a JSON object; not touching it.")
        servers = servers if isinstance(servers, dict) else {}
        if SERVER_KEY in servers and not force:
            raise SetupError(
                f"{path} already has a {SERVER_KEY!r} entry; nothing changed. "
                "Use --force to replace it."
            )
        servers[SERVER_KEY] = entry
        doc[key] = servers
        mode = seen.st_mode & 0o7777
    else:
        doc = config_document(client, entry)

    # Build and encode the new content BEFORE touching the disk.
    try:
        text = json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        data = text.encode("utf-8")
    except RecursionError as exc:
        raise SetupError(f"{path} is nested too deeply to write back safely; not touching it.") from exc
    except (ValueError, UnicodeError) as exc:
        raise SetupError(
            f"{path} contains values that cannot be written back safely ({exc}); "
            "not touching it."
        ) from exc

    if seen is not None:
        backup = path.with_name(f"{path.name}.bak-{now.strftime('%Y%m%d-%H%M%S')}")
        if backup.exists():
            raise SetupError(f"backup {backup} already exists; try again in a second.")
    try:
        if backup is not None:
            try:
                shutil.copy2(path, backup)
                if backup.read_bytes() != raw:
                    raise SetupError(f"backup {backup} does not match the original; not touching it.")
            except OSError as exc:
                raise SetupError(
                    f"cannot write backup {backup} ({exc}); file left untouched"
                ) from exc
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(path, data, mode, seen)
        except OSError as exc:
            raise SetupError(f"cannot write {path} ({exc}); file left untouched") from exc
    except SetupError:
        if backup is not None:
            backup.unlink(missing_ok=True)
        raise
    return backup
