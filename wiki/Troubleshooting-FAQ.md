# Troubleshooting FAQ

## "No credentials configured" / `ConfigMissingError`

The server can't find `CAP_API_KEY` / `CAP_IDENTIFIER` / `CAP_API_PASSWORD`
(directly, via a `.env` file, or via the `CAP_*_CMD` secret-exec variables).

**Fix:**

```bash
uvx capitalcom-mcp init      # interactive wizard, writes a 0600 .env
uvx capitalcom-mcp doctor    # confirm it now loads (no secrets printed)
```

`doctor` reports the active environment, a redacted key/identifier, the
trading flag, and the EPIC allowlist without ever printing a secret. Add
`--login` to also authenticate against the Capital.com API:

```bash
uvx capitalcom-mcp doctor --login
```

If credentials load but you want the *full* effective configuration (caps,
dry-run state, where credentials are sourced from), run:

```bash
uvx capitalcom-mcp config
```

See [[Installation and Setup]] for the full walkthrough.

## The Claude Desktop extension does not start: `uv` not found

The bundle runs through `uv`, and Claude Desktop does not install it. Install
`uv` from <https://docs.astral.sh/uv/getting-started/installation/>, then quit
and reopen Claude Desktop. See [[Bundle Settings]].

If `uv` is installed but the extension still does not start, check its version
with `uv --version`. The bundle from 0.9.2 needs `uv` 0.7.0 or newer. On an older `uv` it
does not start, because it installs with `--no-build`, and older versions refuse
the bundle's own project under that flag. Run `uv self update` (or reinstall
`uv` the way you first installed it), then quit and reopen Claude Desktop.
0.7.0 is the oldest version the bundle from 0.9.2 starts with; a current `uv` is
recommended, because older versions have published security advisories.

## "Daily order limit reached", "Size ... exceeds the limit", "Open position limit reached"

These are the risk limits doing their job. `Daily order limit reached (20/20
today, resets at 00:00 UTC)`: wait for 00:00 UTC or raise
`CAP_MAX_ORDERS_PER_DAY`. `Size 100.0 exceeds the limit of 1.0 set by
CAP_MAX_POSITION_SIZE`: send a smaller size or raise `CAP_MAX_POSITION_SIZE` /
`CAP_MAX_WORKING_ORDER_SIZE`. `Open position limit reached (3/3)`: close a
position or raise `CAP_MAX_OPEN_POSITIONS`. In the Claude Desktop bundle, use
the matching form fields instead. On a live account, raising a limit raises
your real-money risk. Defaults and exact messages: [[Bundle Settings]],
[[Safety Model]].

## "WebSocket streaming is disabled"

`WebSocket streaming is disabled. Set CAP_WS_ENABLED=true to enable.` Turn
streaming on: `CAP_WS_ENABLED=true` on the command line, or the **Live
streaming** field in the bundle form (on by default there). See
[[Bundle Settings]].

## `spawn uvx ENOENT`

A desktop client started from the dock or Start menu may not have
`~/.local/bin` (where `uvx` usually lives) on its `PATH`. Put the absolute path
of `uvx` in the entry's `command`: run `which uvx` in a terminal (for example
`/Users/you/.local/bin/uvx`) and use that instead of `"uvx"`.

## The first start is slow, or the client times out

The first launch of the bundle or of a `uvx` entry downloads Python packages,
which can take longer than the client waits. Start it once in a terminal so the
download is cached: `uvx capitalcom-mcp==0.9.5 doctor` (use the version your
entry pins).

## "Trading is disabled" / `TradingDisabledError` or `EpicNotAllowedError`

Trading is refused unless **both**:

- `CAP_ALLOW_TRADING=true` is set, **and**
- the instrument's EPIC is in `CAP_ALLOWED_EPICS` (comma-separated), or that
  variable is `ALL`.

An EPIC missing from the allowlist fails the preview check `epic_allowed`, and
is refused at execute with `EPIC_NOT_ALLOWED`, even with trading enabled;
missing/false `CAP_ALLOW_TRADING` gives `TRADING_DISABLED`. Trading on/off is
checked on every trading call (preview, execute, close, cancel, amend). The
allowlist is checked when a preview is made and again when it is executed;
close, cancel and amend are **not** checked against the allowlist, so you can
always manage what is already open. Read-only tools (market data, positions,
history) keep working regardless. Set both env vars (e.g.
`CAP_ALLOW_TRADING=true`, `CAP_ALLOWED_EPICS=BTCUSD,GOLD`) and re-check with
`uvx capitalcom-mcp config`. In the Claude Desktop extension, turn on **Allow
trading** and fill in **Allowed EPICs** in the extension's settings instead; the
message then names that form field. Full details in [[Safety Model]] and
[[Bundle Settings]].

## Streaming tools do nothing / hang / aren't available

The four `cap_stream_*` tools (`cap_stream_prices`, `cap_stream_candles`,
`cap_stream_alerts`, `cap_stream_portfolio`) need streaming on. On the command
line that is `CAP_WS_ENABLED=true`, which defaults to `false`: set it, restart
the server (via your client), and confirm with `uvx capitalcom-mcp config` that
`CAP_WS_ENABLED = True`. In the Claude Desktop extension streaming is **on by
default** (the **Live streaming** form field); if it was turned off, turn it on
and restart the extension. See [[Configuration Reference]], [[Bundle Settings]]
and the streaming recipe in [[Recipes]].

Streams on quiet or closed markets send a keep-alive every 60 seconds, so they
no longer drop after 5 minutes without data. A stream whose session ended
starts a new session and resumes, and streams survive an account switch. A
quiet market can still return few or no ticks in the window: that is the
market, not a fault.

## `AUTH_FAILED` with `error.invalid.api.key` or `error.invalid.details`

`error.invalid.api.key`: the API key is missing or paused (check it in your
Capital.com account settings). The broker does not check it again for up to a
minute, so wait before retrying. `error.invalid.details`: the identifier or the
API password is wrong. Run `uvx capitalcom-mcp doctor` to see which value is
missing.

## `RATE_LIMITED`

The broker's limit was reached. Logins are limited to 1 per second and 20 per
5 minutes **per API key, shared by everything that uses the key** (another
client, a script, a second copy of the server). Order creation is limited to
1000 per hour, and amending a pending order counts. Otherwise the limit is 10
requests per second per endpoint. Wait, then try again. After a close, cancel
or amend, a message ending "Nothing was sent again; wait before trying again."
means the request was refused: wait and repeat it. A message saying "The
request may already have been processed" (the limit came with an HTTP 5xx)
means the outcome is unknown: check `cap_trade_positions_list` /
`cap_trade_orders_list` before repeating it. If the broker rate-limited
only the confirmation, you get a `TIMEOUT` result instead (see below): check
`cap_trade_positions_list` / `cap_trade_orders_list` first. After an execute,
read the end of the message: if it says the order was or may have been sent, do
not send it again before checking the same two lists.

## `INTERNAL_ERROR: State file is locked`

Another process of the same user is holding the SDK state file (it stores
previews and session state). On a command-line install the file is shared by
every server instance and by the SDK's own CLI, so a second client, a script or
a running `capctl` command can hold it. The Claude Desktop extension has its
own file (`~/.config/capital-mcp/bundle-state.json`) that nothing else uses, so
there only a second copy of the extension can hold it. The SDK waits about 10 seconds for the lock before failing and takes
over a lock older than about 5 seconds, so wait a moment and retry. If no
other process is running and it persists, remove the lock file named in the
message.

## `INTERNAL_ERROR: The order count in the state file cannot be read`

The `order_counter` entry of the SDK state file is damaged, for example after
an edit by hand. A preview and an order stop with this error and nothing is
sent: counted from zero, the entry would lift the daily order limit.
`cap://risk-policy` shows `orders_today: null` meanwhile. The message names
the file (the Claude Desktop extension has its own,
`~/.config/capital-mcp/bundle-state.json`). Correct the entry to
`{"date": "YYYY-MM-DD", "count": N}` with today's date in UTC and the number
of orders sent today, and save the file as valid JSON in UTF-8 without a byte
order mark. If you remove the entry instead, orders already sent today are no
longer counted.

## `UPSTREAM_ERROR: HTTP 404: error.not-found.epic` (or `dealId`)

The broker does not know the id it was given. The message keeps the broker's
code and ends with what to do:

- `error.not-found.epic` — the EPIC is not an instrument on this account's
  platform. Find the exact EPIC with `cap_market_search`.
- `error.not-found.dealId` — the broker found no open position (for a position
  tool) or no working order (for an order tool) with this deal id on the active
  account. It may be closed already, belong to another account, or be an id of
  the other kind; a confirmation's `dealId` is not always the position's id.
  List both with `cap_trade_positions_list` and `cap_trade_orders_list`.
- `error.invalid.dealReference` — pass the `dealReference` that the execute,
  close, cancel or amend call returned.
- `error.invalid.watchlist` — list the watchlists with `cap_watchlists_list`.
- `error.invalid.resolution` — use MINUTE, MINUTE_5, MINUTE_15, MINUTE_30,
  HOUR, HOUR_4, DAY or WEEK.

Nothing was changed by such a call.

## A trade returned `TIMEOUT` — what do I do?

A deal confirmation can come back `TIMEOUT` when the server could not read
it or the broker did not decide in time. The request **was sent**, so its
outcome is unknown. `confirmation.error` gives the code and message when the
confirmation could not be read. **Do not blindly retry the same execute call**
— the original order may already be live, and a retry could double it up.

Instead, reconcile:

- `cap_trade_positions_list` / `cap_trade_orders_list` — see if the position
  or order actually exists, or
- `cap_trade_confirm_get` / `cap_trade_confirm_wait` with the original
  `deal_reference` — poll for the real outcome.

Only decide on a next action (retry, adjust, or leave it) once you know what
actually happened. See "Ambiguous confirmations" in [[Safety Model]].

## `421 Misdirected Request` or `403 Forbidden Origin` over HTTP

You run the server with `--transport http` on `127.0.0.1` behind a reverse proxy
or a tunnel, and the client gets one of these two answers. With FastMCP 4.2.9 and
later, a server that listens on `127.0.0.1` or `localhost` answers only requests
addressed to that local address:

- `421`: the `Host` header names another host, usually your public host name
  that the proxy passes on. Set `FASTMCP_HTTP_ALLOWED_HOSTS='["mcp.example.com"]'`.
- `403`: the `Origin` header names another site. Set
  `FASTMCP_HTTP_ALLOWED_ORIGINS='["https://client.example"]'` to the origin your
  client sends (your proxy can be set to log it).

Set them in the server's environment; [[Client Setup]] shows the command.
Putting them into the `CAP_ENV_FILE` file is not enough: FastMCP does not look
at that setting.
Both values are JSON lists: without the brackets and quotes the server does not
start (`Input should be a valid list`). Write the host without `https://` and
the origin with it. The server logs a warning that names the first `Host` it
refuses; it logs nothing about a refused `Origin`.

The check is meant to stop other websites open in your browser from calling the
endpoint, which has no authentication: leave it on. The allowed list is not
authentication either: the proxy or tunnel must still authenticate callers. A
fresh install takes the newest FastMCP the server allows, even with a pinned
server version, so this can appear without a new server release. stdio (the
default, also in the Claude Desktop extension) is not affected.

## How does version pinning work?

`uvx capitalcom-mcp` (no version) reuses the release already in its cache, so
it neither tracks the latest release nor stays fixed: what you get depends on
what was cached. Use `uvx capitalcom-mcp@latest …` to refresh. For production
or real-money use, pin the exact version in your client config, e.g.
`"args": ["capitalcom-mcp==0.9.5"]` (CLI: `uvx capitalcom-mcp==0.9.5 run …`).
Pin to a version you've reviewed and bump deliberately after reading the
CHANGELOG.

Separately from pinning, the tool **surface** itself (names, parameters,
semantics) is a stable contract within a major version, enforced by an
automated snapshot test — see [[API Stability]]. Pinning protects against
*any* change, including additive ones; the stability contract protects you
even if you don't pin, as long as you stay on the same major version. Before 1.0.0 a minor release
may still change a default (see [[API Stability]]), so pin if you depend on
today's behavior.

## See also

- [[Safety Model]] — the guardrails behind the errors above
- [[Error Reference]] — every error type the server can raise
- [[Configuration Reference]] — every environment variable and its default
- [[Client Setup]] — exact per-client config snippets
