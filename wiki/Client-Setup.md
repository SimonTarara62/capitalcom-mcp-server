# Client Setup

This page has the exact config for each MCP client. Every client uses the
same `command` / `args` / `env` shape; only the file location (and, for VS
Code, the root key) differs. Commands are written `uvx capitalcom-mcp <subcommand>`;
after `pipx install capitalcom-mcp` or `pip install capitalcom-mcp` you can drop
the `uvx ` prefix.

The first run, in this order:

1. `uvx capitalcom-mcp init` creates `~/.config/capital-mcp/.env` (owner-only).
2. `uvx capitalcom-mcp doctor` checks it. It finds that file without any extra
   variable.
3. Add the server with one of: `uvx capitalcom-mcp setup --client <name> --write`;
   the Cursor or VS Code link below (the entry it adds reads the `init` file by
   default); or the Claude Desktop bundle (it uses only the values typed into
   its form and never reads any `.env`, so steps 1 and 2 do not apply to it).

The CLI looks for credentials in this order: `CAP_ENV_FILE`, then `./.env` in
the working directory, then the `init` file, then the SDK's own
`~/.config/capital-cli/.env`. Putting `"CAP_ENV_FILE": "<path from init>"` in
a client's `env` keeps secrets out of the client config file; you can instead
put `CAP_API_KEY` / `CAP_IDENTIFIER` / `CAP_API_PASSWORD` directly in `env`,
though `CAP_ENV_FILE` (or the `CAP_*_CMD` secret-exec variables) is the safer
default. See [[Installation and Setup]] for why.

## Claude Desktop bundle

Download `capitalcom-mcp-v0.9.3.mcpb`
from the [latest GitHub Release](https://github.com/SimonTarara62/capitalcom-mcp-server/releases/latest)
and open it in Claude Desktop (Settings → Extensions also works). Fill in the
form: API key, identifier and API password, the environment (`demo` or
`live`; **live is real money**, start with `demo`), and optionally trading.
Trading is off by default and needs **Allowed EPICs** to be set. The bundle
needs `uv` installed on your machine (Claude Desktop does not provide it; see the
[official install page](https://docs.astral.sh/uv/getting-started/installation/)).
It never reads a `.env` file: it uses only the values you enter in the client.
The bundle is provided as a convenience and is not part of the stability promise; its format is still experimental upstream.

## One-click install (Cursor and VS Code)

Cursor: paste this link into your browser's address bar; Cursor opens its
install prompt.

```text
cursor://anysphere.cursor-deeplink/mcp/install?name=capitalcom&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJjYXBpdGFsY29tLW1jcD09MC45LjMiLCJydW4iLCItLXRyYW5zcG9ydCIsInN0ZGlvIl19
```

VS Code: [Add to VS Code](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522capitalcom%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522capitalcom-mcp%253D%253D0.9.3%2522%252C%2522run%2522%252C%2522--transport%2522%252C%2522stdio%2522%255D%257D)

The links add the server entry only, pinned to this release, and carry no
credentials. The entry they add reads the `init` file by default, so run
`uvx capitalcom-mcp init` first (and `uvx capitalcom-mcp doctor` to check it).

**VS Code:** the link installs the server into your VS Code **user profile**,
while `uvx capitalcom-mcp setup --client vscode --write` writes the workspace
file `.vscode/mcp.json` of the folder you run it in. Use one or the other, not
both.

## Let `setup` write the config for you

`uvx capitalcom-mcp setup --client <claude-desktop|claude-code|cursor|vscode>`
prints the exact configuration for your machine (it points at the credentials
file `init` writes). Add `--write` to merge it into the client's config file:
it backs up the existing file first, refuses a file it cannot parse as plain
JSON, keeps all your other servers, and replaces an existing `capitalcom` entry
only with `--force`. For Claude Code it prints the `claude mcp add-json`
command instead. `--no-pin` drops the version pin. `--link` prints the
one-click link for Cursor or VS Code.

The snippets below are the manual form of the same entry. `setup` generates it
pinned to the installed version (`capitalcom-mcp==0.9.3`), which is recommended
for real-money use (see [Pinning](#pinning-for-production--real-money-use)).

## Claude Desktop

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

## Claude Code

```bash
claude mcp add --transport stdio \
  --env CAP_ENV_FILE=/Users/you/.config/capital-mcp/.env \
  capitalcom -- uvx capitalcom-mcp
```

## Cursor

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

## VS Code (Copilot)

`.vscode/mcp.json` — note the root key is `servers`, not `mcpServers`, and
each entry needs `"type": "stdio"`:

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

## Windsurf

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

## ChatGPT

ChatGPT requires a **remote** server — stdio launchers (the config shapes
above) are not supported. Run the server with streamable-HTTP instead:

```bash
CAP_ENV_FILE=/home/you/.config/capital-mcp/.env \
  uvx capitalcom-mcp run --transport http --host 127.0.0.1 --port 8000
# endpoint: http://127.0.0.1:8000/mcp (a reverse proxy on the same machine
# forwards public HTTPS traffic to it)
```

The HTTP endpoint has **no authentication**: anyone who can reach the port can
use your account through the server. Bind it to `127.0.0.1` unless it sits
behind a reverse proxy that terminates TLS **and** authenticates callers, and
never expose it directly to the internet.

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

Once your server is reachable over HTTPS,
enable **Developer Mode** in ChatGPT
(Settings → Connectors → Advanced) and add the server URL ending in `/mcp`.
ChatGPT's **Deep Research** connector calls two read-only tools, `search` and
`fetch`, which this server implements natively; the rest of the tool surface
requires Developer Mode to access.

## Pinning for production / real-money use

`uvx capitalcom-mcp` without a version reuses the release already in its
cache (it fetches the newest one only the first time), so it can lag behind.
Use `uvx capitalcom-mcp@latest …` to refresh. For production or real-money use,
pin the exact version so an unexpected update can't change tool behavior under
you:

```json
{
  "mcpServers": {
    "capitalcom": {
      "command": "uvx",
      "args": ["capitalcom-mcp==0.9.3"],
      "env": { "CAP_ENV_FILE": "/Users/you/.config/capital-mcp/.env" }
    }
  }
}
```

The CLI form is `uvx capitalcom-mcp==0.9.3 run …`. Pin to a version you've
reviewed, and bump deliberately after reading the CHANGELOG. See
[[API Stability]] for what a version pin actually protects you against.

## See also

- [[Installation and Setup]] — install, generate credentials, run the wizard
- [[Configuration Reference]] — every environment variable the `env` block can set
- [[Troubleshooting FAQ]] — fixes for the most common setup issues
