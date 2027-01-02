# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.9.5] - 2027-01-02

### Changed
- **The name says "unofficial" wherever it stands alone.** The title in the
  MCP Registry entry (`server.json`), the heading of the README and of the wiki
  home page are now "Capital.com MCP (unofficial)", the name the Claude Desktop
  extension and the server itself already had. The same goes for the footer of
  every prompt, the banner of `capitalcom-mcp init`, the first line of the
  instructions the server sends to a client, and the issue templates.
  `capitalcom-mcp --help` describes itself as "Unofficial Capital.com MCP
  server". This project is not
  made or endorsed by Capital.com, and the name should not suggest otherwise.
  Registry entries of earlier versions keep their old title; they cannot be
  edited.

### Fixed
- **An id the broker does not know gets a plain sentence.** `UPSTREAM_ERROR`
  for an unknown EPIC, deal id, deal reference or watchlist id, and for a
  candle resolution the broker does not accept, still carries the broker's
  code (`HTTP 404: error.not-found.epic`, for example) and now ends with what
  to do, such as "Find the exact EPIC with cap_market_search." Other broker
  answers are unchanged.
- **A refused call is one line in the server log.** Every error from the SDK
  under a tool, resource or prompt (a missing `confirm`, a limit, a broker
  answer) wrote a full traceback to the log the client shows. It is now one
  line with the tool, the error code and the message. An unexpected error and
  every `INTERNAL_ERROR` keep their traceback.
- **The descriptions of `cap_session_switch_account` and `cap_session_login`**
  said a switched account falls back to the broker's default when the session
  is renewed. Since 0.9.0 the chosen account is kept; the descriptions now say
  so.

## [0.9.4] - 2026-12-31

### Changed
- **Requires `capitalcom-cli` 0.8.3** (`>=0.8.3,<0.9`). What you see:
  - **A redirect is an error, not a result.** An answer with an HTTP 3xx
    status, for example from a proxy or a sign-in page between you and the
    broker, now ends a tool with `UPSTREAM_ERROR`, naming the status and the
    host the redirect points to. Before, close, cancel, amend and
    `cap_watchlists_delete` returned a result as if the request had gone
    through, and an order returned a `TIMEOUT` confirmation. For a request
    that changes something the text says that it may have been processed:
    check before repeating it. An order answered this way stays counted and
    its preview stays used. Three cases stay as they were: when only the
    confirmation of a request the broker already took is answered with a
    redirect, the result has a `TIMEOUT` confirmation with the reason in
    `confirmation.error`; a preview whose read of the market is answered
    with one reports a failed `market_details` check; and
    `cap_session_logout` still ends the local session.
  - **A damaged order count stops an order.** When the `order_counter` entry
    of the state file cannot be read (a hand-edited file, for example), a
    preview and an order end with an error that names the file; nothing is
    sent. Before, some such entries were read as "no orders today".
  - **An order sent around midnight UTC no longer resets the day's order
    count**, which could let `CAP_MAX_ORDERS_PER_DAY` be exceeded when several
    processes share the state file.
  - **A saved login is used only with the API key it was made with.** The
    first call after the update logs in once more. An install that still
    runs `capitalcom-cli` 0.8.2 and shares the state file ignores
    this: it still uses a login made with another key, and the newer one logs
    in again after each run of the older one that logs in or switches the
    account.
  - **A rate limit answered with an HTTP 5xx on a request that changes
    something** now ends with the sentence that it may have been processed,
    like other 5xx answers.
- **Requires `fastmcp` 4.2.9** (`>=4.2.9,<5`). From that version on, the HTTP
  transport on `127.0.0.1` or `localhost` answers only requests addressed to
  that local address: another `Host` gets `421 Misdirected Request`, another
  `Origin` gets `403 Forbidden Origin`. Behind a reverse proxy or tunnel, set
  `FASTMCP_HTTP_ALLOWED_HOSTS` (and, if the client sends an `Origin`,
  `FASTMCP_HTTP_ALLOWED_ORIGINS`) to JSON lists in the server's environment,
  as "Remote / VPS hosting" in the README describes. A fresh install of 0.9.3
  already got a FastMCP with this check. stdio, also in the Claude Desktop
  extension, is not affected.
- The Claude Desktop bundle ships `capitalcom-cli` 0.8.3 and `fastmcp` 4.2.11.

### Fixed
- **`cap://risk-policy` stays readable when the order count cannot be read.**
  With `capitalcom-cli` 0.8.3, which a fresh install of 0.9.3 already
  resolved, a damaged `order_counter` entry made the resource fail. It now
  shows `orders_today: null`. A running server shows the same when the state
  file can no longer be read at all; a server that is started with such a
  file still fails while it loads the saved login.

### Security
- **Before `capitalcom-cli` 0.8.3, the connection of the streaming tools
  could follow a redirect, also to another host, and the session tokens went
  along** (with recent versions of `websockets`). The connection now fails
  with `UPSTREAM_ERROR`. Requests to the REST API never followed a redirect.
  This is fixed in `capitalcom-cli` 0.8.3, which this version requires. If
  you installed with pip or uvx, update `capitalcom-cli` to 0.8.3 to get the
  fix, even on 0.9.3; the Claude Desktop bundle gets it with this release.
- **After a new API key for the same login, the saved login of the old key
  was still used until it ended**, up to 10 minutes after its last use. Fixed
  in `capitalcom-cli` 0.8.3 as well.

## [0.9.3] - 2026-12-19

### Changed
- **Requires `capitalcom-cli` 0.8.2** (`>=0.8.2,<0.9`). What you see: an order
  whose confirmation could not be read is now returned as a result with its
  `dealReference` and a `TIMEOUT` confirmation (with `confirmation.error` when
  the cause is known), no longer as an error; if the answer to the order itself
  could not be read, the result has no `dealReference`. The daily limit counts
  an order right before it is sent, so a failed order counts unless the broker
  certainly refused it. Demo and live keep their own saved login and selected
  account; the first start after the update logs in again, and an older
  install that shares the state file keeps its own login. Malformed
  identifiers (empty, `.` or `..`, with a slash, backslash, percent sign or
  invisible character, or longer than 1000 characters) are refused with
  `INVALID_REQUEST` before anything is sent.
- **The release workflow refuses a release it cannot classify.** The jobs that
  draft and publish the GitHub Release stop unless the build says "final" or
  "candidate"; before, anything else was handled as one of the two. No release
  was affected. `RELEASING.md` now says to open a draft pull request for a
  candidate, because a pushed branch alone starts no CI.
- **A dropped connection on a request that changes something is now
  `UPSTREAM_ERROR`** (on an execute it was `INTERNAL_ERROR`).

### Fixed
- **Close, cancel, amend and the other changing tools now say the right thing
  once.** On close, cancel and amend a timeout, dropped connection or HTTP 5xx
  ends with "The request may already have been processed; check
  cap_trade_positions_list and cap_trade_orders_list before repeating it."
  Watchlist, preference and demo top-up changes keep the SDK's own sentence
  ("The broker may have processed this request: check the current state
  before repeating it."), said once. A rate-limited close, cancel or amend
  (429) says nothing was sent again, where it used to say it may have been
  processed. An execute error says once whether the order may have been sent.

### Security
- **Before `capitalcom-cli` 0.8.2, an identifier that contained path characters
  could make a tool call a different broker endpoint than its own**, including
  with trading switched off. This is fixed in `capitalcom-cli` 0.8.2, which this version
  requires. If you installed with pip or uvx, update `capitalcom-cli` to 0.8.2
  to get the fix, even on 0.9.2; the Claude Desktop bundle gets it with this
  release.
- **A changing request can no longer land on another account** when the
  account is switched at the same moment: close, cancel, amend, watchlist and
  preference changes are refused with `PREVIEW_ACCOUNT_MISMATCH`, as execute
  already was.
- **The tool that packs the Claude Desktop bundle no longer installs `tmp`
  0.0.33**, which has two published advisories (GHSA-52f5-9888-hmc6,
  GHSA-ph9p-34f9-6g65). An override in `ci/mcpb/package.json` lifts it to a
  fixed version. This is build tooling only: `tmp` is not part of the bundle,
  the wheel or the source distribution, and the files a build produces are the
  same as before.

## [0.9.2] - 2026-12-15

No tool, resource, prompt, parameter, default or error changed. The changes
below are to how releases are built, signed, published and checked, and to the
Claude Desktop bundle. They apply from 0.9.2.

### Added
- **Signed provenance for the wheel, the source distribution, the Claude
  Desktop bundle, `requirements.txt`, the SBOM and `api_surface.json`**, and a
  signed SBOM for the wheel and the bundle.
- **`requirements.txt` in each release**, with a hash for every package in the
  whole dependency tree, for `pip install --require-hashes -r requirements.txt`.
- **`api_surface.json` in each release**: the public surface of that version.
- **"Verifying a release"** in [SECURITY.md](SECURITY.md#verifying-a-release):
  the commands that check a release's files, and what the checks do not show.
- **`uv sync --locked --extra dev` and `make lock`** in the contributor guides.

### Changed
- **The Claude Desktop bundle carries the server code and a lock**, and it
  installs exactly the locked versions. From 0.9.2 it needs `uv` 0.7.0 or newer;
  on an older `uv` it does not start.
- **A release starts from a pushed version tag** and waits for the maintainer's
  approval before it is uploaded to PyPI. Its files and tag cannot be changed
  after publication.
- **The Docker image runs as a non-root user** and is built from a pinned base
  image.

### Security
- **Workflows are pinned by commit** and checked by zizmor.
- **Dependencies are locked** and audited on every pull request.

## [0.9.1] - 2026-12-13

0.9.1 is a patch release: no tool, resource, prompt or parameter was removed or
renamed, and no default changed. **LIVE limits are unchanged.** It needs
`capitalcom-cli` 0.8.1 (`capitalcom-cli>=0.8.1,<0.9`), which pip and uvx install
for you.

### Fixed
- **Streams on quiet or closed markets no longer lose the connection after 5
  minutes.** The SDK now sends a keep-alive every 60 seconds.
- **A stream whose session ended starts a new session and resumes.** Streams
  also survive an account switch.
- **A trade call whose session ended is retried once**, and only after the same
  account is active again. If it is not, you get `AUTH_FAILED` and nothing is
  sent again.
- **Lists longer than 50 items are split** into several requests, so a long
  `epics` list in `cap_market_search` no longer
  fails at the broker.
- **`cap_trade_preview_position` reports the open-position limit.** The new
  check `max_open_positions` is in `checks`, so a preview no longer passes when
  the execute call would be refused for it. The check is skipped, with a note,
  if the positions cannot be read; the limit is still checked at execute.
- **Execute errors say whether the order was sent.** When an error came after
  the broker accepted the order, the message ends with "The order was sent
  before this error. Do not send it again; check cap_trade_positions_list and
  cap_trade_orders_list." When the server cannot know (the order request itself
  failed ambiguously, for example by timeout; the preview state cannot be read;
  or `CAP_PREVIEW_REUSE=allow`, where every error except a refusal made before
  sending counts), it ends with "The order may have been sent before this
  error. Do not send it again before checking cap_trade_positions_list and
  cap_trade_orders_list."
- **An unexpected error on the order request is coded.** A broken connection or
  an unreadable answer to the order request (not a timeout) used to reach the
  client as an uncoded error with no warning. It is now `INTERNAL_ERROR` with
  the may-have-been-sent sentence, unless the order was certainly not sent.
- **Amend tools refuse a level together with a distance on the same side**
  (`stop_level` with `stop_distance`, `profit_level` with `profit_distance`)
  with `INVALID_REQUEST`, before anything is sent.
- **A future `to_date` counts as now** in `cap_account_history_activity` and
  `cap_account_history_transactions`.
- **Prompts: a word where a number is expected** (for example `duration_minutes`
  or `lookback_periods`) gives `INVALID_REQUEST: <argument> must be a number, for
  example <n>.` instead of a validation-library message. The example is 30 for
  minutes or a duration, 1 for a percentage and 100 for a count such as
  `lookback_periods`.
- **`market_scan` refuses `lookback_periods` outside 1–1000** and asks for a
  value such as `lookback_periods=24`, instead of building a scan that
  `cap_market_prices` would refuse.
- **Small numbers print as plain decimals** in error and check messages
  (`0.00005`, not `5e-05`).

### Added
- **Error code `RATE_LIMITED`** (the broker's HTTP 429). The message says "The
  broker's rate limit was reached." once, then one sentence for the call. Read
  tools: "Nothing was sent again; wait before trying again."
  `cap_trade_positions_close`, `cap_trade_orders_cancel` and the two amend
  tools: "The request may already have been processed; check
  cap_trade_positions_list and cap_trade_orders_list before repeating it."
  Execute: the order-sent or may-have-been-sent sentence above, or the read-tool
  sentence when the order was certainly not sent. The stream tools return it as
  `code` in their error data, with the read-tool sentence.
- **`AUTH_FAILED` carries the broker's code**: `error.invalid.api.key` (the API
  key is missing or paused; the broker does not check it again for up to a
  minute) or `error.invalid.details` (wrong identifier or password).
- **`cap_account_history_transactions` returns `truncated` and
  `oldest_returned`.** The broker returns at most 100 rows per query;
  `truncated: true` means older rows may have been cut, and `oldest_returned` is the
  oldest row's date. Narrow the dates to see more. The existing keys are
  unchanged.

### Changed
- **Refusal messages start with a capital letter** (`Give search_term or
  epics.`, `This server is pinned to account ...`). The wording after the first
  letter is unchanged. If you match on text, match on the error code instead.
- **Tool descriptions** mention the list split, the reconnect of streams and
  what to do after `RATE_LIMITED` or `AUTH_FAILED`. Descriptions are
  documentation and may change in any release.

### Documentation
- Error Reference: `EPIC_NOT_ALLOWED` is returned by execute; `RISK_LIMIT` covers
  the daily, size and open-position limits; `RATE_LIMITED` and the broker codes
  of `AUTH_FAILED`, with the broker's limits (logins: 1 per second and 20 per 5
  minutes per API key, shared by everything that uses the key; order creation:
  1000 per hour, amends of pending orders included; otherwise 10 requests per
  second per endpoint).
- Bundle Settings: which limits are checked at preview and at execute, and the
  full form-error message. Safety Model: form problems are tool errors for the
  stream tools too; amending a pending order counts against the hourly order
  limit; the one retry of a trade call. Troubleshooting: a paused API key,
  `RATE_LIMITED` and the shared login budget, streams on quiet markets.
- The README no longer says "New in 0.8.0" on the bundle section.

## [0.9.0] - 2026-11-29

0.9.0 makes the server usable out of the box, above all through the Claude
Desktop bundle. It is the last release before the 1.0.0 freeze. **LIVE limits
are unchanged:** on a live account the defaults are still 20 orders per day, 3
open positions and order size 1.0. No tool, resource, prompt or parameter was
removed or renamed. It needs `capitalcom-cli` 0.8 (`capitalcom-cli>=0.8,<0.9`),
which pip and uvx install for you. The Claude Desktop bundle needs `uv`
installed on your machine, because Claude Desktop uses it to start the server.

### Changed
- **Demo limits are higher.** With `CAP_ENV=demo` and no limit set, the defaults
  are now 200 orders per day (was 20), 10 open positions (was 3) and order size
  100000 (was 1.0). A limit you set yourself always wins. To get the old demo
  behaviour set `CAP_MAX_ORDERS_PER_DAY=20`, `CAP_MAX_OPEN_POSITIONS=3`,
  `CAP_MAX_POSITION_SIZE=1.0` and `CAP_MAX_WORKING_ORDER_SIZE=1.0`. Live is
  unchanged.
- **`capitalcom-mcp config` and `doctor` show the effective limits**, each marked
  `(default)` when it comes from `CAP_ENV` and `(set)` when you configured it.
- **The Claude Desktop bundle streams by default.** The new **Live streaming**
  form field is on, so the `cap_stream_*` tools work without any setup. Streaming
  is read-only. Turn the field off to get the old behaviour.
- **`cap://allowed-epics`: `mode` is now `ALL` or `SPECIFIC`.** It was `WILDCARD`
  or `SPECIFIC`; `cap://status` already said `ALL`.
- **Every argument error now starts with `INVALID_REQUEST`**, for example
  `INVALID_REQUEST: direction must be BUY or SELL (got 'LONG').` You used to get
  the validation library's multi-line text. A `size` that is not a positive,
  finite number and an empty `search` query are refused the same way.
- **`cap_market_search` needs a `search_term` or `epics`.** With neither it is
  refused with `INVALID_REQUEST` instead of returning an arbitrary list.
- **Amend keeps what you do not mention.** `cap_trade_positions_amend` and
  `cap_trade_orders_amend` now re-send the current stop, take-profit, level and
  expiry for the fields you leave out, because the broker removes anything an
  amend omits. Use `remove_stop` / `remove_profit` to remove one on purpose.
  Carrying a trailing stop through an amend is best effort: the SDK could not
  verify it against the broker on release day, and the stop is re-sent at the
  current distance, which can be tighter than the original trail. On a working
  order a trailing stop becomes a fixed stop.
- **Previews are stricter.** A position preview fails the `market_open` check
  when the market is closed. A working-order preview does not: a working order
  can be previewed and placed on a closed market (the broker accepts it; the SDK
  could not verify more than the cases tried on release day). A stop or
  take-profit level combined with a distance or amount for the same side fails
  `exclusive_inputs`. A preview is tied to the account it was made on: executing
  it on another account is refused with the new code `PREVIEW_ACCOUNT_MISMATCH`.
- **Executing a failed preview gives `PREVIEW_CHECKS_FAILED`** (it was
  `PREVIEW_NOT_FOUND`), and the message lists each failed check. Failed previews
  are now stored until they expire.
- **Refusal texts changed.** The daily limit reads `Daily order limit reached
  (20/20 today, resets at 00:00 UTC). The limit is set by
  CAP_MAX_ORDERS_PER_DAY.` and the size limit `Size 100.0 exceeds the limit of
  1.0 set by CAP_MAX_POSITION_SIZE.` Inside the bundle these, the open-position
  message and the streaming message add a sentence naming the form field to
  change. On a live account, a message about a limit also ends with `This is a
  real-money account.`
- **Streaming off has its own code**, `STREAMING_DISABLED` (it was
  `SESSION_EXPIRED`). The message text is the same.
- **The selected account survives a re-login.** If you switch account and the
  session is later renewed, you stay on the account you chose. A
  `CAP_DEFAULT_ACCOUNT_ID` pin still takes precedence.
- **`cap_trade_orders_amend` is no longer marked idempotent** in its tool
  annotations.
- **`cap_stream_portfolio` has a new result shape.** Each snapshot has
  `timestamp` (ISO 8601 UTC ending in `Z`), `total_pnl` and `positions`, each
  position with exactly `deal_id`, `epic`, `direction`, `size`, `open_level`,
  `current_price`, `pnl` and `currency`. The first snapshot comes at once, then
  at most one per `update_interval_s` as prices move, and every snapshot re-reads
  your open positions from the broker (so `update_interval_s` below 1 is treated
  as 1). The result keeps the last 20 snapshots; nothing open gives
  `status: no_positions`. When the stream fails, the error result returns the
  snapshots collected so far (`snapshots`, with their count in
  `snapshots_before_error`). Update any code that read the old keys.
- **`cap_stream_prices` and `cap_stream_candles` throttle per EPIC** (candles: per
  EPIC and resolution) instead of with one shared clock.
- **Limits are checked again at execute.** `cap_trade_execute_position` and
  `cap_trade_execute_working_order` re-check the allowed markets, the daily order
  limit and the size limit against the settings in force when you execute,
  before anything is sent. A preview made in advance, or before a restart with
  tighter settings, is refused with `EPIC_NOT_ALLOWED` or `RISK_LIMIT` (for
  example `Daily order limit reached (2/2 today, …)`) instead of being placed.
  The refusals the SDK gave before (`TRADING_DISABLED`, `DRY_RUN_ENABLED`,
  `CONFIRM_REQUIRED`, `PREVIEW_EXPIRED`, `PREVIEW_ALREADY_USED`,
  `PREVIEW_ACCOUNT_MISMATCH`, …) still come first, unchanged, except the
  open-position limit, which is checked after these. A stored preview that
  cannot be read is refused (`RISK_LIMIT: this preview cannot be re-checked
  …`). Executes are processed one at a time within a server process, so
  parallel calls cannot pass the daily limit. Two separate server processes
  sharing one state file are not coordinated.
- **A working-order amend no longer silently removes a distance-based stop or
  take-profit.** If the order holds its stop (or take-profit) as a distance and
  the amend does not mention that side, it is refused with `INVALID_REQUEST`
  and nothing is sent: pass `stop_distance` / `profit_distance` again, or
  `remove_stop` / `remove_profit`.
- **A problem in the bundle form is reported by every tool** instead of a
  disconnect. A value that does not parse, an **Environment** other than `demo`
  or `live` (`"Environment" must be demo or live.`), **Allow trading** on with
  **Allowed EPICs** empty, or an unusable state folder no longer stops the
  server (the client showed only "Connection closed"). The server starts with
  trading and streaming off (on demo when the environment is not valid), and
  every tool answers `CONFIG_INVALID: <the problem> Change it in the extension's
  settings, then restart the extension.` (for the state folder: `Fix the
  folder, then restart the extension.`); the resources return the same text as
  data. Nothing is sent to Capital.com in that mode.
- **More messages name the bundle form field**: trading off ("Allow trading"),
  a market outside the allowlist ("Allowed EPICs"), the account pin ("Default
  account ID") and an invalid configuration that names a setting. On live,
  "Allow trading" and "Allowed EPICs" also say it is a real-money account.
- **Stricter arguments.** `cap_stream_alerts` refuses an alert without a
  positive `level` or with a `direction` other than `ABOVE` / `BELOW` (case does
  not matter); `"UP"` used to run silently with no triggers. `cap_market_prices`
  refuses `max` outside 1–1000 and a `from_date` / `to_date` that is not
  `YYYY-MM-DDTHH:MM:SS` (UTC; a trailing `Z` and fractional seconds are accepted
  and dropped, a bare date is refused). The history tools refuse a `last_period`
  below 1.
  All with `INVALID_REQUEST`, before any broker call.
- **EPICs are upper-cased.** Every `epic` / `epics` argument is upper-cased
  before use: `btcusd` used to pass the allowlist and then fail at the broker.
- **Prompts describe what the tools really return.** `trade_proposal` no longer
  promises a margin figure or profit and loss. `live_price_monitor` says it
  returns once with the last ticks. `live_portfolio_monitor` reads prices and
  P&L from the stream. `real_time_alerts` states its `auto_stop` / `auto_close`
  behaviour. `execute_trade` and `position_review` use the real field names and
  error codes.

### Added
- **Bundle form fields:** **Live streaming**, **Max orders per day**, **Max
  order size** (it sets both the position and the working-order limit), **Max
  open positions** and **Default account ID**. The limit fields start empty,
  which means the default for the environment. A value that is not a positive
  number is reported by every tool with a message naming the field (the value
  is not echoed). The form links to a new wiki page,
  [Bundle Settings](https://github.com/SimonTarara62/capitalcom-mcp-server/wiki/Bundle-Settings),
  which covers every field, the limits and each refusal message.
- **The bundle keeps its own state file**, `~/.config/capital-mcp/bundle-state.json`
  (in a folder only you can read). It no longer shares the daily order counter,
  previews and login session with the command-line tool. A preview made before
  the upgrade is not found afterwards: create it again.
- `position_deal_id` on `cap_trade_execute_position`: the id to give
  `cap_trade_positions_get`. It is present only when the order opened a new
  position, not when it only reduced or closed one, was rejected or had no
  confirmation. `confirmation.dealId` is the order id.
- The `account` marker (demo or live) on the results of
  `cap_trade_positions_close`, `cap_trade_orders_cancel`,
  `cap_trade_positions_amend` and `cap_trade_orders_amend`. Amend results also
  carry `amend_request`, what was actually sent.
- `remove_stop` and `remove_profit` on both amend tools. `remove_stop` cannot be
  combined with a new stop, and on a position not with `guaranteed_stop` or
  `trailing_stop` (`INVALID_REQUEST`).
- `cap://risk-policy` gains `effective_limits` (value and `default` / `set` source
  of each limit), `orders_today`, `orders_reset_at_utc`, `streaming_enabled`,
  `preview_ttl_s` and `environment`. The existing `limits` block is unchanged.
  `orders_today` is `null` when the state cannot be read.
- `cap_stream_portfolio` snapshots carry prices and P&L: `total_pnl` and, per
  position, `current_price`, `pnl`, `open_level`, `direction`, `size` and
  `currency`. `positions_monitored` counts the positions open at the start.
- History beyond 24 hours: `cap_account_history_activity` takes a window of up
  to 31 days with `from_date` / `to_date` (fetched a day at a time, newest
  first). Dates are read as UTC. `cap_account_history_transactions` returns at
  most 100 rows, newest first. `last_period` stays limited to 86400 seconds and
  is ignored when a date is given.
- Prompts accept plain text: `live_price_monitor` takes `GOLD, SILVER` and
  `real_time_alerts` takes `GOLD:2050, BTCUSD:60000` (JSON still works). A
  malformed or duplicate alert and an invalid market code are named in the
  prompt, never guessed at or dropped.
- `direction` (`BUY` / `SELL`) and the working-order `type` (`LIMIT` / `STOP`)
  are enums in the tool schemas. Lower case is still accepted.
- `suggested_size` on a preview whose size is not a multiple of the broker's
  increment: the nearest valid size.
- New error codes `PREVIEW_ACCOUNT_MISMATCH` and `STREAMING_DISABLED`. Every
  stream failure returned as data carries a code: `INVALID_REQUEST` for a refused
  call, `INVALID_DURATION` for a `duration_s` outside 1–600, the SDK's own code
  for an SDK error, and `INTERNAL_ERROR` for an unexpected failure.

### Fixed
- Amending only a stop no longer drops the take-profit, and amending only a
  working order's level no longer clears its stop and take-profit.
- A preview on a closed market no longer passes and then fails at the broker.
- The size-increment refusal no longer tells you to pass a command-line flag; it
  names the nearest valid size.
- Activity and transaction history older than 24 hours can be reached: the date
  window was ignored before. `last_period` above 86400 is refused with a clear
  message instead of a raw broker error.
- `cap_stream_prices` on several EPICs no longer returns ticks for only the
  busiest one.
- The preview's `normalized_request` always echoes the full request, also when a
  check failed.
- `live_price_monitor` and `real_time_alerts` no longer fail on plain-text
  arguments.

### Security
- **On a live account each install has its own daily order budget.** The
  bundle keeps its own counter, so the bundle and a command-line install
  together can place up to twice the daily limit, and after this upgrade the
  bundle's counter starts at 0. This is a real-money account: keep that in mind
  if you use both.
- The bundle ignores every ambient `CAP_*` and `CAPCTL_*` setting. It reads only
  what you type in its form: the form values reach the server under bundle-only
  names and everything else is discarded, so a leftover environment variable or
  `.env` file can no longer make the bundle live, switch trading on or raise a
  limit.
- The bundle's state folder must be a real directory (a symbolic link is
  refused) and is set to mode 0700.
- The test suite uses a private state file, so running the tests, including the
  demo end-to-end tests, can no longer use up your own daily order counter.

## [0.8.1] - 2026-11-29

0.8.1 is a pre-freeze cleanup. No tool, resource, prompt or parameter was added,
removed or renamed, and no default changed.

### Fixed
- `cap_session_login` and `cap_session_switch_account` now refuse to switch away
  from the account pinned by `CAP_DEFAULT_ACCOUNT_ID` (`INVALID_REQUEST`).
  Before, the switch was reported as done and silently undone by the next call,
  so you could keep trading on an account you thought you had left.
- `cap_session_login` with `account_id` now ends on that account even when it
  reuses an existing session. Before, the argument was ignored there (as the
  description then said).
- `cap_session_switch_account` refuses a blank `account_id`, and
  `cap_session_login` treats a blank one as not given. Switching to the account
  that is already active is a no-op that sends nothing to the broker. The pin is
  read from the SDK session's own config, ignoring surrounding whitespace, and
  `cap_session_login` without `account_id` now returns the pinned account.
- `cap_trade_positions_amend`, `cap_trade_orders_amend` and
  `cap_account_preferences_set` refuse a call with nothing to change
  (`INVALID_REQUEST`) instead of sending an empty request to the broker.
- Previews report their real remaining lifetime in `expires_in_seconds`; it was
  always 120.
- `cap://market-cache/{epic}` now reports the market's dealing rules (it read
  them from the wrong place).
- `cap_stream_alerts` returns at most 100 triggered alerts and adds `truncated`;
  `alerts_triggered` still counts all of them.
  Its error result also carries `alerts_triggered`.

### Changed
- The stability contract (`docs/api-stability.md`) now also covers error codes,
  `CAP_*` setting names, CLI subcommands and options, and the credentials lookup
  order, each enforced by a test. The MCPB bundle is explicitly outside the
  promise.
- The generated Configuration Reference now lists the MCP-layer settings
  (`CAP_ENV_FILE`, `CAP_MCP_*`, `CAP_*_CMD`) and marks `CAP_PING_INTERVAL_S` as
  reserved (it has no effect).
- The `cap_session_switch_account` and `cap_session_login` descriptions now say
  a switch lasts until the session is re-created; set `CAP_DEFAULT_ACCOUNT_ID`
  to keep one account.
- One parameter description changed: `cap_session_login.account_id` now says the
  account is applied to a reused session too (it said it was ignored).

## [0.8.0] - 2026-11-29

0.8.0 makes installation easier. No tool or parameter changed. One behaviour
change: where the server looks for credentials (see Fixed).

### Added
- `capitalcom-mcp setup --client <claude-desktop|claude-code|cursor|vscode>`:
  prints the client configuration by default (pointing at the credentials file
  `capitalcom-mcp init` writes); `--write` merges it into the client's config
  file after a timestamped backup; `--link` prints a one-click install link for
  Cursor or VS Code. It never writes a secret.
- One-click install links for Cursor and VS Code in the README and the wiki
  Client Setup page, pinned to the release.
- An MCPB bundle (`capitalcom-mcp-vX.Y.Z.mcpb`) attached to each GitHub Release
  for Claude Desktop. Credentials are entered in the client's form and stored
  by the client. New in this release; it needs `uv` on the machine if the
  client does not provide it.
- A description on every tool parameter, and fuller tool descriptions (when to
  use each tool, the alternative, side effects). No tool, parameter or
  behaviour changed. The tool list a client loads is larger: about 50,000
  characters instead of about 28,000.
- `capitalcom-mcp --version` prints the installed version.
- `pydantic>=2.0` is now a declared dependency (it was only a transitive one).

### Changed
- `capitalcom-mcp init` now points to `capitalcom-mcp setup --client` instead of
  printing a JSON snippet.

### Fixed
- `run`, `doctor` and `config` now find the credentials file that `init`
  writes without `CAP_ENV_FILE`. Precedence: `CAP_ENV_FILE`, then `./.env` in
  the working directory, then the `init` file, then the SDK's
  `~/.config/capital-cli/.env`. A client entry without an `env` block (such as
  the install links add) therefore finds the credentials after `init`.
- `setup --write` prints the same credentials line as print mode.

### Security
- The bundle ignores every ambient `.env` file and `CAP_*_CMD` variable and
  uses only the values entered in the client.
- The release workflow packs the bundle in a job without write access.
- `init` creates the credentials file with owner-only permissions from the first
  byte; every workflow declares read-only default permissions.

## [0.7.0] - 2026-11-29

0.7.0 carries the last planned default changes before 1.0.0.

### Added
- `format` parameter on `cap_market_prices`: `compact` (the default) returns the
  columns `t`, `o`, `h`, `l`, `c`, `v` with mid prices, `full` returns the
  previous response. The default response for GOLD is about 3,500 characters
  instead of about 59,000.
- `format` is an enum in the `cap_market_prices` tool schema; an invalid
  `format` is refused with `INVALID_REQUEST`.
- An `account` marker (`{environment, account_id}`) on the results of
  `cap_trade_preview_position`, `cap_trade_preview_working_order`,
  `cap_trade_execute_position` and `cap_trade_execute_working_order`, so the
  demo or live account is visible in every preview and result.
- Stream error data (returned by the four `cap_stream_*` tools) now carries a
  `code`. New code `INVALID_DURATION`.
- A code-to-meaning table on the wiki Error Reference page, and a
  troubleshooting entry for a locked state file.

### Changed
- **Default change:** `cap_market_prices` returns 50 candles (was 200) in the
  compact format. For the previous response pass `format="full"` and `max=200`.
- **Default change:** the four `cap_stream_*` tools stream for 30 seconds by
  default (was 300). For the previous length pass `duration_s` explicitly (up to
  600).
- The `cap_stream_*` tools refuse a `duration_s` outside 1 to 600 seconds with
  `INVALID_DURATION`, returned as data (0.6.0 accepted any value). The three
  monitoring prompts say when a requested duration was limited to 10 minutes.
- **Default change:** the three monitoring prompts default to 1 minute instead of
  5 and refuse a non-positive or non-finite duration; a requested duration above
  10 minutes is limited to 10 and the prompt says so.
- The `CONFIRM_REQUIRED` message now tells the caller to pass `confirm=true`.


## [0.6.0] - 2026-11-29

### Added
- A title and annotations (read-only, destructive, idempotent and open-world
  hints) on all 42 tools, so clients can label them and ask before a tool that
  changes state. The Tools Reference shows whether each tool changes state.

### Changed
- Requires FastMCP 4 (`fastmcp>=4.2,<5`). The tool names, parameters and
  schemas are unchanged.
- Requires Python 3.11 or newer (3.10 is no longer supported). Tested on
  Python 3.11 to 3.14.

### Removed
- Python 3.10 support. On Python 3.10 stay on 0.5.x (`capitalcom-mcp==0.5.0`).

### Fixed
- The server now reports its own version to clients (it used to report the
  FastMCP version).

## [0.5.0] - 2026-11-29

### Added
- `CAP_PREVIEW_REUSE` setting (`block`, `allow`, `ask`). The mode is shown in
  `cap://risk-policy`, `config` and `doctor`.
- Error code `PREVIEW_ALREADY_USED`, also listed in the `execute_trade` prompt.

### Changed
- A preview can now be executed only once by default (`CAP_PREVIEW_REUSE=block`).
  Set `allow` for the old behaviour. `ask` behaves like `block` for now.
  Requires `capitalcom-cli` 0.7.
- Errors from broker-backed tools now start with their error code, as in
  `PREVIEW_ALREADY_USED: <message>`.

### Notes
- A `REJECTED` deal confirmation (the broker accepted the request and then
  rejected the deal) still uses the preview; create a new one.

### Fixed
- The known issue from 0.4.0: a preview could be executed more than once.

## [0.4.1] - 2026-11-29

### Added
- Documentation for the optional audit log (`CAP_AUDIT_LOG`): what it records,
  what it leaves out, and how to enable it.
- `SECURITY.md`: a threat model and a note on release provenance.

### Changed
- `RELEASING.md`: the Glama steps now reflect its automatic release on every
  GitHub Release (update the pinned version first; no manual build).
- Packaging: licence metadata now uses the SPDX form (PEP 639). No change to
  the licence itself.
- Docs: the README and the wiki's Client Setup page now warn that the HTTP
  transport has no authentication, and their example binds to `127.0.0.1`.

## [0.4.0] - 2026-11-28

### Added
- CLI: a `config` command (redacted effective configuration + credential source)
  and a `doctor --login` flag that verifies authentication. `doctor` now prints
  actionable guidance (pointing to `init`) when credentials are missing.
- API-surface snapshot test (`tests/test_api_surface_snapshot.py`) and a
  published stability contract (`docs/api-stability.md`) freezing the 42 tools,
  4 resources, and 7 prompts. The surface is now enforced in CI.
- `RELEASING.md` (maintainer release checklist, including the directory
  updates) and a rewritten `ROADMAP.md` with the release sequence to 1.0.0.
- Offline guard tests for version consistency and the CI end-to-end job.
- Repository docs and tooling added since 0.3.4: the wiki sources under
  `wiki/` with `make wiki`, `make wiki-check` and `make wiki-publish`, an
  extension guide (`docs/extending.md`) and a list of good first issues
  (`docs/good-first-issues.md`).

### Changed
- CI: the full demo end-to-end job now **fails** when the demo secrets are
  missing instead of reporting success, also runs in the weekly schedule, and
  is skipped on forks.
- API stability policy: added a "Before 1.0.0" section — the contract takes
  full effect at 1.0.0; until then a minor release may change a default, always
  listed here under **Changed**.

### Known issues
- A trade preview can be executed more than once until it expires (120 s by
  default). Do not retry an execute call without checking open positions and
  orders first. A fix is planned for the next minor release.

## [0.3.4] - 2026-06-15

### Added
- Non-blocking `pip-audit` dependency-audit workflow (weekly + on push) that
  surfaces known advisories in the resolved dependency tree without gating
  releases.
- Weekly scheduled CI run that re-resolves and retests against the latest
  in-range `capitalcom-cli` SDK, catching upstream regressions between commits.

### Changed
- Documented a **Tool Stability Policy** in `SECURITY.md` (tool names/semantics
  are stable within a major version; behaviour-changing edits ship as a new tool
  name or documented deprecation — anti "rug-pull").
- README now recommends **pinning the exact version** (`capitalcom-mcp==…`) for
  production / real-money use. No code or tool behaviour changes.

## [0.3.3] - 2026-06-15

### Fixed
- The server now **starts without credentials**: the app is built lazily on the
  first broker call instead of eagerly in the lifespan. This lets MCP
  directories (e.g. Glama) introspect the tool list, and is friendlier for MCP
  clients (a missing-credential error now surfaces on first use, not at launch).

### Added
- `Dockerfile` (+ `.dockerignore`) that runs the stdio server and starts
  credential-free; a foundation for Glama checks and container/VPS hosting.

## [0.3.2] - 2026-06-15

### Changed
- Clarified the **unofficial** status on disclaimer-less surfaces: the PyPI
  summary and MCP Registry description now lead with "Unofficial", and the
  FastMCP server display name is "Capital.com MCP (unofficial)". No code or
  tool behavior changes. (This project is not affiliated with Capital.com.)

## [0.3.1] - 2026-06-15

### Fixed
- MCP Registry server name now uses the correct GitHub namespace casing
  (`io.github.SimonTarara62/...`) so OIDC-authenticated registry publishing
  succeeds. The README ownership marker and registry badge were aligned to match.

## [0.3.0] - 2026-06-15

### Added
- Official MCP Registry manifest (`server.json`) and automated registry publishing.
- Full README reference for all 42 tools, 4 resources, and 7 prompts.
- Community-health files: CONTRIBUTING, SECURITY, CODE_OF_CONDUCT, issue/PR
  templates, Dependabot config.
- PyPI version/Python/downloads and MCP Registry badges.

### Changed
- Built-in prompts now carry a consistent footer and explicit two-phase safety
  reminders.
- Enriched PyPI metadata (classifiers, keywords, project URLs).

## [0.2.0] - 2026-06-14

### Changed
- Re-platformed onto the published `capitalcom-cli` SDK; removed the vendored
  broker engine.
- Relicensed MIT → Apache-2.0.

### Added
- `capitalcom-mcp` CLI (`run` / `doctor` / `init`), streamable-HTTP transport,
  full end-to-end test suite driving every tool against the demo API, and PyPI
  Trusted Publishing.

[Unreleased]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.9.3...HEAD
[0.9.3]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.9.2...v0.9.3
[0.9.2]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/SimonTarara62/capitalcom-mcp-server/releases/tag/v0.2.0
