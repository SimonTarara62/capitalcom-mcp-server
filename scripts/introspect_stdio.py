"""Start a server command the way a client does and check that it lists its tools.

Usage: python3 scripts/introspect_stdio.py --min-tools N -- COMMAND [ARGS...]

Unlike ``printf ... | COMMAND`` it keeps the server's input open until the answers have
arrived: the server shuts down at end of input and can drop an answer still pending.

Standard library only, no shell.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

import smoke_bundle

FIRST_REPLY_SECONDS = 60.0
STDERR_TAIL_LINES = 40


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else argv
    if "--" not in given or not given[given.index("--") + 1 :]:
        print("introspect: usage: introspect_stdio.py --min-tools N -- COMMAND [ARGS...]", file=sys.stderr)
        return 2
    split = given.index("--")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-tools", type=int, required=True, help="fail below this many tools")
    args = parser.parse_args(given[:split])
    cmd = given[split + 1 :]

    with tempfile.TemporaryDirectory(prefix="introspect-") as tmp:
        stderr_path = Path(tmp) / "stderr.txt"
        try:
            version, tools = smoke_bundle.handshake(
                cmd, dict(os.environ), FIRST_REPLY_SECONDS, stderr_path
            )
            if tools < args.min_tools:
                raise smoke_bundle.SmokeError(f"{tools} tools, expected at least {args.min_tools}")
        except (smoke_bundle.SmokeError, OSError, KeyError, ValueError) as exc:
            print(f"introspect: FAILED: {exc}", file=sys.stderr)
            if stderr_path.exists():
                text = stderr_path.read_text(encoding="utf-8", errors="replace")
                print("\n".join(text.splitlines()[-STDERR_TAIL_LINES:]), file=sys.stderr)
            return 1
    print(f"introspect: version {version}, {tools} tools, clean exit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
