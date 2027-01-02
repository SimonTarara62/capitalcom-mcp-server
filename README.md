<!-- mcp-name: io.github.SimonTarara62/capitalcom-mcp-server -->

# Capital.com MCP (unofficial)

Self-hosted **Model Context Protocol (MCP)** server for the **Capital.com Open
API**, written in Python on [FastMCP](https://github.com/jlowin/fastmcp). It
exposes **42 safe, guarded trading and market-data tools** — two-phase
execution, allowlists, demo-first — to any MCP client, over stdio or HTTP. Built
on the tested [`capitalcom-cli`](https://github.com/SimonTarara62/capitalcom-cli)
broker engine (SDK).

**Works with** Claude Desktop · Claude Code · Cursor · VS Code (Copilot) ·
Windsurf · ChatGPT — any MCP client.

[![PyPI version](https://img.shields.io/pypi/v/capitalcom-mcp.svg?cacheSeconds=3600)](https://pypi.org/project/capitalcom-mcp/)
[![Python versions](https://img.shields.io/pypi/pyversions/capitalcom-mcp.svg?cacheSeconds=3600)](https://pypi.org/project/capitalcom-mcp/)
[![CI](https://github.com/SimonTarara62/capitalcom-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/SimonTarara62/capitalcom-mcp-server/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP%20Registry-listed-0098FF)](https://registry.modelcontextprotocol.io/?search=io.github.SimonTarara62/capitalcom-mcp-server)
[![Glama quality score](https://glama.ai/mcp/servers/SimonTarara62/capitalcom-mcp-server/badges/score.svg)](https://glama.ai/mcp/servers/SimonTarara62/capitalcom-mcp-server)
[![VerifyMCP score](https://verifymcp.io/badge/simontarara62-capitalcom-mcp-server/capitalcom-mcp.svg)](https://verifymcp.io/servers/simontarara62-capitalcom-mcp-server/capitalcom-mcp)
[![PyPI downloads](https://img.shields.io/pypi/dm/capitalcom-mcp.svg?cacheSeconds=3600)](https://pypi.org/project/capitalcom-mcp/)

VerifyMCP score: automated third-party scan of the published package; not a security audit or an endorsement.

> ⚠️ **Unofficial & educational.** Not affiliated with Capital.com. Trading is
> risky and this is not financial advice. Trading is **disabled by default**;
> all trades are two-phase (preview → confirm → execute) with allowlists and
> size/rate limits. Start on a **demo** account. Apache-2.0 licensed.

## Install

Commands in this README are written `uvx capitalcom-mcp <subcommand> …`. After
`pipx install capitalcom-mcp` or `pip install capitalcom-mcp` you can drop the
`uvx ` prefix. `uvx` needs no clone and no install: it runs the package in an
isolated environment and reuses it from its cache on later runs. Run
`uvx capitalcom-mcp@latest …` to refresh to the newest release, or pin a
version (see [Pinning](#pinning-for-production--real-money-use)). From 0.9.2,
the files listed in `SHA256SUMS` (the wheel, the source distribution, the
bundle, `requirements.txt`, the SBOM and `api_surface.json`) carry signed
provenance that you can check yourself: see
[Verifying a release](SECURITY.md#verifying-a-release).

```bash
uvx capitalcom-mcp --version     # smoke test
```

The first run is three steps, in this order:

1. [Add your credentials](#1-add-your-credentials-once): `uvx capitalcom-mcp init`
2. [Check them](#2-check-them): `uvx capitalcom-mcp doctor`
3. [Add the server to your client](#3-add-the-server-to-your-client):
   `uvx capitalcom-mcp setup --client <claude-desktop|claude-code|cursor|vscode> --write`,
   or a one-click link (Cursor, VS Code), or the bundle (Claude Desktop).

### Claude Desktop bundle

Download `capitalcom-mcp-v0.9.5.mcpb`
from the [latest GitHub Release](https://github.com/SimonTarara62/capitalcom-mcp-server/releases/latest)
and open it in Claude Desktop (Settings → Extensions also works). Fill in the
form: API key, identifier and API password, the environment (`demo` or
`live`; **live is real money**, start with `demo`), and optionally trading.
Trading is off by default and needs **Allowed EPICs** to be set. Live streaming
is on by default (read-only), and three advanced fields set the limits (orders
per day, order size, open positions); leave them empty to get the default for
your environment (live stays strict: 20 orders, 3 positions, size 1.0). The bundle
needs `uv` installed on your machine (Claude Desktop does not provide it; see the
[official install page](https://docs.astral.sh/uv/getting-started/installation/)).
From 0.9.2, the bundle needs `uv` 0.7.0 or newer. 0.7.0 is the oldest version
the bundle starts with; a current `uv` is recommended, because older versions
have published security advisories. `uv self update` (or the installer you
first used) updates it. The bundle carries the server code
and a lock, so it installs exactly the tested versions, and it has signed
provenance: see
[Verifying a release](SECURITY.md#verifying-a-release).
Every field, the limits and what each refusal means are on the
[Bundle Settings wiki page](https://github.com/SimonTarara62/capitalcom-mcp-server/wiki/Bundle-Settings).
It uses only the values you enter in the form (no `.env` file or other
environment setting is read), so steps 1 and 2 do not apply to it.
The bundle is provided as a convenience and is not part of the stability promise; its format is still experimental upstream.

### Command line (`uvx`, `pipx`)

No clone required. Install a persistent command with pipx if you prefer it
to `uvx`:

```bash
pipx install capitalcom-mcp
```

### Pinning for production / real-money use

`uvx capitalcom-mcp` without a version reuses whatever release is in its cache
(and fetches the newest one the first time). That is fine for trying it out,
but for production or real-money use, **pin the exact version** so an
unexpected update can't change tool behavior under you:

```json
{
  "mcpServers": {
    "capitalcom": {
      "command": "uvx",
      "args": ["capitalcom-mcp==0.9.5"],
      "env": { "CAP_ENV_FILE": "/Users/you/.config/capital-mcp/.env" }
    }
  }
}
```

The CLI form is `uvx capitalcom-mcp==0.9.5 run …`. Pin to a version you have
reviewed, and bump deliberately after reading the [CHANGELOG](CHANGELOG.md).
`setup` generates this same entry, pinned to the version you have installed.

Pinning the version does not pin the packages it depends on: a plain
`uvx capitalcom-mcp` resolves the newest dependencies that the package's version
ranges allow. Each release from 0.9.2 carries a `requirements.txt` with a hash
for every package in the whole dependency tree. Download it, install it into a
virtual environment with `pip install --require-hashes -r requirements.txt` (or
`uv pip install --require-hashes -r requirements.txt`), and point your client at
the `capitalcom-mcp` command of that environment. Check the files first: see
[Verifying a release](SECURITY.md#verifying-a-release).

## 1. Add your credentials (once)

Get an API key in the Capital.com app: **Settings → API integrations** (make a
**demo** key first). Then run the wizard:

```bash
uvx capitalcom-mcp init
```

It writes `~/.config/capital-mcp/.env` (owner-only, mode `0600`). The CLI looks
for credentials in this order: `CAP_ENV_FILE`, then `./.env` in the working
directory, then this `init` file, then the SDK's own
`~/.config/capital-cli/.env`.

Prefer a secret manager? Set `CAP_API_KEY_CMD` / `CAP_IDENTIFIER_CMD` /
`CAP_API_PASSWORD_CMD` to a command that prints the secret (e.g.
`op read op://vault/...`, `pass ...`). The secret is fetched at launch and never
written to disk or to your client config.

## 2. Check them

```bash
uvx capitalcom-mcp doctor
```

It finds the file `init` wrote without any extra variable and prints the
configuration with secrets redacted. Two more checks:

```bash
uvx capitalcom-mcp config          # effective settings + credential source (offline)
uvx capitalcom-mcp doctor --login  # verify authentication against the API
```

## 3. Add the server to your client

Pick one of these:

- **`setup --write`:** `uvx capitalcom-mcp setup --client <claude-desktop|cursor|vscode> --write`
  writes the whole entry for you. For Claude Code, run
  `uvx capitalcom-mcp setup --client claude-code` (no `--write`) and execute
  the command it prints.
- **One click** (Cursor, VS Code): the entry the link adds reads the `init`
  file by default, so it finds your credentials.
- **The bundle** (Claude Desktop): see [above](#claude-desktop-bundle).

Cursor: paste this link into your browser's address bar; Cursor opens its
install prompt.

```text
cursor://anysphere.cursor-deeplink/mcp/install?name=capitalcom&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJjYXBpdGFsY29tLW1jcD09MC45LjUiLCJydW4iLCItLXRyYW5zcG9ydCIsInN0ZGlvIl19
```

VS Code: [Add to VS Code](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522capitalcom%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522capitalcom-mcp%253D%253D0.9.5%2522%252C%2522run%2522%252C%2522--transport%2522%252C%2522stdio%2522%255D%257D).

The links add the (unofficial) server entry only, pinned to this release, and
carry no credentials.

**VS Code:** the link installs the server into your VS Code **user profile**,
while `uvx capitalcom-mcp setup --client vscode --write` writes the workspace
file `.vscode/mcp.json` of the folder you run it in. Use one or the other, not
both.

The snippets below are the manual form of the same entry. `setup` generates it
pinned to the installed version (`capitalcom-mcp==0.9.5`), which is recommended
for real-money use (see [Pinning](#pinning-for-production--real-money-use)).
Pasting `"CAP_ENV_FILE": "<path from init>"` keeps secrets out of the client
file; or put `CAP_API_KEY`/`CAP_IDENTIFIER`/`CAP_API_PASSWORD` directly in `env`.

### Claude Desktop
`~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) /
`%APPDATA%\Claude\claude_desktop_config.json` (Windows):

```json
{
  "mcpServers": {
    "capitalcom": {
      "command": "uvx",
      "args": ["capitalcom-mcp"],
      "env": { "CAP_ENV_FILE": "/Users/you/.config/capital-mcp/.env" }
    }
  }
}
```

### Claude Code
```bash
claude mcp add --transport stdio \
  --env CAP_ENV_FILE=/Users/you/.config/capital-mcp/.env \
  capitalcom -- uvx capitalcom-mcp
```

### Cursor
`~/.cursor/mcp.json` (global) or `.cursor/mcp.json` (project):

```json
{
  "mcpServers": {
    "capitalcom": {
      "command": "uvx",
      "args": ["capitalcom-mcp"],
      "env": { "CAP_ENV_FILE": "/Users/you/.config/capital-mcp/.env" }
    }
  }
}
```

### VS Code (Copilot)
`.vscode/mcp.json` — note the root key is `servers` and `type: "stdio"`:

```json
{
  "servers": {
    "capitalcom": {
      "type": "stdio",
      "command": "uvx",
      "args": ["capitalcom-mcp"],
      "env": { "CAP_ENV_FILE": "/Users/you/.config/capital-mcp/.env" }
    }
  }
}
```

### Windsurf
`~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "capitalcom": {
      "command": "uvx",
      "args": ["capitalcom-mcp"],
      "env": { "CAP_ENV_FILE": "/Users/you/.config/capital-mcp/.env" }
    }
  }
}
```

### ChatGPT
ChatGPT requires a **remote** server (stdio is not supported) — see
[Remote / VPS hosting](#remote--vps-hosting). Once your server is reachable over
HTTPS, enable **Developer Mode** (Settings → Connectors → Advanced) and add the
server URL ending in `/mcp`. ChatGPT **Deep Research** connectors call two
read-only tools, `search` and `fetch`, which this server implements; full custom
tools require Developer Mode.

## Remote / VPS hosting

Run with streamable-HTTP instead of stdio:

```bash
CAP_ENV_FILE=/home/you/.config/capital-mcp/.env \
  uvx capitalcom-mcp run --transport http --host 127.0.0.1 --port 8000
# endpoint: http://127.0.0.1:8000/mcp (a reverse proxy on the same machine
# forwards public HTTPS traffic to it)
```

Or via env (handy in systemd): `CAP_MCP_TRANSPORT=http`, `CAP_MCP_HOST`,
`CAP_MCP_PORT`. The HTTP endpoint has **no authentication**: anyone who can
reach the port can use your account through the server. Bind it to `127.0.0.1`
unless it sits behind a reverse proxy that terminates TLS **and** authenticates
callers, and never expose it directly to the internet.

**Behind a reverse proxy or tunnel, name your public host.** While the server
listens on `127.0.0.1` or `localhost`, FastMCP 4.2.9 and later answers only
requests addressed to that local address. A request whose `Host` header names
another host gets `421 Misdirected Request`; one whose `Origin` header names
another site gets `403 Forbidden Origin`. The check is meant to stop other
websites open in your browser from calling the endpoint. A proxy or tunnel that
passes your public host name on needs that name in the allowed list. Set it in
the server's environment, as in the command below (in a systemd unit: an
`Environment=` line). Putting it into the `CAP_ENV_FILE` file is not enough:
FastMCP does not look at that setting.

```bash
CAP_ENV_FILE=/home/you/.config/capital-mcp/.env \
FASTMCP_HTTP_ALLOWED_HOSTS='["mcp.example.com"]' \
  uvx capitalcom-mcp run --transport http --host 127.0.0.1 --port 8000
```

If the client sends an `Origin` header and is answered with 403, add
`FASTMCP_HTTP_ALLOWED_ORIGINS='["https://client.example"]'` the same way. Both
values are JSON lists: without the brackets and quotes the server does not
start. Write the host without `https://` and the origin with it. The server
logs a warning that names the first `Host` it refuses; it logs nothing about a
refused `Origin`.

The allowed list is not authentication: the proxy or tunnel must still
authenticate callers, or anyone who learns the address can use your account.
Leave the check on.

## What's inside — tools, resources & prompts

This server exposes **42 tools**, **4 resources**, and **7 guided prompts**. All
tool names are prefixed `cap_` except the two ChatGPT Deep Research adapters
(`search`, `fetch`). Mutating tools require `confirm=true`; trades are two-phase.
The full surface is a stable contract — see [API stability](docs/api-stability.md).

### Session & account

| Tool | What it does |
| --- | --- |
| `cap_session_status` | Current login/session state. |
| `cap_session_login` | Authenticate (optionally `force=true`). |
| `cap_session_ping` | Keep-alive / liveness check. |
| `cap_session_logout` | End the session. |
| `cap_session_switch_account` | Switch the active trading account. |
| `cap_account_list` | List accounts and the active account id. |
| `cap_account_preferences_get` | Read account preferences (e.g. hedging mode). |
| `cap_account_preferences_set` | Update preferences (`confirm` required). |
| `cap_account_history_activity` | Account activity history. |
| `cap_account_history_transactions` | Transaction history. |
| `cap_account_demo_topup` | Top up a **demo** balance (`confirm` required). |

### Market data

| Tool | What it does |
| --- | --- |
| `cap_market_search` | Search instruments by term. |
| `cap_market_get` | Full market details + snapshot for an EPIC. |
| `cap_market_navigation_root` | Top-level market navigation nodes. |
| `cap_market_navigation_node` | Drill into a navigation node. |
| `cap_market_prices` | Historical OHLC candles (50 by default, compact format; `format="full"` for the full response). |
| `cap_market_sentiment` | Client long/short positioning. |

### Trading (read → preview → execute → manage)

| Tool | What it does |
| --- | --- |
| `cap_trade_positions_list` | Open positions. |
| `cap_trade_positions_get` | One position by deal id. |
| `cap_trade_orders_list` | Working (pending) orders. |
| `cap_trade_confirm_get` | Fetch a deal confirmation by reference. |
| `cap_trade_confirm_wait` | Poll until a deal confirms (or times out). |
| `cap_trade_preview_position` | **Phase 1**: validate a market position (no execution). |
| `cap_trade_preview_working_order` | **Phase 1**: validate a working order. |
| `cap_trade_execute_position` | **Phase 2**: execute a previewed position (`confirm`). |
| `cap_trade_execute_working_order` | **Phase 2**: place a previewed working order (`confirm`). |
| `cap_trade_positions_close` | Close a position (`confirm`). |
| `cap_trade_orders_cancel` | Cancel a working order (`confirm`). |
| `cap_trade_positions_amend` | Amend stop/limit on a position (`confirm`). |
| `cap_trade_orders_amend` | Amend a working order (`confirm`). |

### Watchlists

| Tool | What it does |
| --- | --- |
| `cap_watchlists_list` | List watchlists. |
| `cap_watchlists_get` | Get one watchlist's markets. |
| `cap_watchlists_create` | Create a watchlist (`confirm`). |
| `cap_watchlists_add_market` | Add an EPIC (`confirm`). |
| `cap_watchlists_remove_market` | Remove an EPIC (`confirm`). |
| `cap_watchlists_delete` | Delete a watchlist (`confirm`). |

### Streaming (WebSocket; requires `CAP_WS_ENABLED=true`)

| Tool | What it does |
| --- | --- |
| `cap_stream_prices` | Live bid/ask updates for EPICs. |
| `cap_stream_candles` | Live OHLC candle updates. |
| `cap_stream_alerts` | Threshold price alerts. |
| `cap_stream_portfolio` | Live position/P&L updates. |

### ChatGPT Deep Research adapters

| Tool | What it does |
| --- | --- |
| `search` | Read-only instrument search (ChatGPT connector contract). |
| `fetch` | Read-only instrument fetch by id (ChatGPT connector contract). |

### Resources

| URI | What it returns |
| --- | --- |
| `cap://status` | Session/connection status snapshot. |
| `cap://risk-policy` | Active risk policy (trading flag, caps). |
| `cap://allowed-epics` | The trading EPIC allowlist. |
| `cap://market-cache/{epic}` | Cached market snapshot for an EPIC. |

### Guided prompts

Prompts are reusable workflows your client can launch by name. They emit
step-by-step guidance that orchestrates the tools above — they never trade on
their own.

| Prompt | Purpose |
| --- | --- |
| `market_scan` | Scan a watchlist for opportunities (prices + sentiment). |
| `trade_proposal` | Design a risk-sized trade and validate it via preview. |
| `execute_trade` | Safely execute a previously previewed trade. |
| `position_review` | Review open positions and working orders. |
| `live_price_monitor` | Stream prices and flag threshold moves. |
| `real_time_alerts` | Configure and watch live price alerts. |
| `live_portfolio_monitor` | Stream live portfolio P&L with a threshold. |

## Safety model
- Trading off unless `CAP_ALLOW_TRADING=true` **and** the EPIC is in
  `CAP_ALLOWED_EPICS` (or `ALL`).
- Two-phase execution; `confirm=true` required for mutations.
- Size, open-position, and daily-order caps; `CAP_DRY_RUN=true` blocks all
  executions. A `TIMEOUT` confirmation means the request was sent and its outcome is unknown
  (`confirmation.error` says why it could not be read) — reconcile, don't blindly retry.
- **One preview, one order.** By default a preview can be executed once
  (`CAP_PREVIEW_REUSE=block`). A repeat is refused with `PREVIEW_ALREADY_USED`.
  `allow` restores the old behaviour (repeat until the preview expires); `ask`
  is reserved for a later release and behaves like `block` today. If the
  outcome of an execute call is unknown (timeout, network error, a redirect or
  a broker 5xx), the preview stays used: check positions and orders, then create a new
  preview. If the broker rejected the order (4xx), the preview can be executed
  again. A `REJECTED` deal confirmation (the broker accepted the request and
  then rejected the deal) still uses the preview: create a new one. Tool errors from the broker layer start with their error code, as in
  `PREVIEW_ALREADY_USED: ...`.

### Audit log (optional)

Set the environment variable `CAP_AUDIT_LOG` to a file path and the server
appends one JSON line for every **executed** trade change (execute, close,
cancel, amend), with the time, environment, account id, instrument, size, deal
reference and broker outcome. It is off by default.

```json
{
  "mcpServers": {
    "capitalcom": {
      "command": "uvx",
      "args": ["capitalcom-mcp"],
      "env": {
        "CAP_ENV_FILE": "/Users/you/.config/capital-mcp/.env",
        "CAP_AUDIT_LOG": "/Users/you/.config/capital-mcp/audit.jsonl"
      }
    }
  }
}
```

It never contains API keys, passwords or session tokens. Previews, blocked
attempts, read-only calls and calls that fail with an error are not recorded, so
the broker's own history stays the authoritative record. See the wiki's Safety Model page
for the details.

## Development
```bash
make install   # editable MCP + capitalcom-cli SDK from PyPI
make check     # ruff + mypy + pytest (offline; no network/credentials)
```

End-to-end tests drive **every** tool through the MCP against the **demo** API
(read, watchlists, account switch, preview/execute/amend/close/cancel, streaming).
They place real demo orders and clean up after themselves, so use a demo `.env`
with trading + streaming enabled:

```bash
# demo .env: CAP_ALLOW_TRADING=true, CAP_ALLOWED_EPICS=GOLD, CAP_WS_ENABLED=true
CAP_MCP_E2E=1 pytest -m e2e -v
```

## Contributing

Contributions are welcome — this is a community project. Start with
[CONTRIBUTING.md](CONTRIBUTING.md), browse
[good first issues](docs/good-first-issues.md), and see the
[roadmap](ROADMAP.md) for where it's heading. The architecture and a worked
"add a tool" example are in [docs/extending.md](docs/extending.md).

## License
Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
