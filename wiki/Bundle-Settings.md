# Bundle Settings

> ⚠️ **Unofficial and educational.** This project is not affiliated with, and
> not endorsed by, Capital.com. Nothing here is financial advice, and trading
> carries risk of loss — always start on a demo account.

This page is for you if you installed the **Claude Desktop bundle** (the
`.mcpb` file), typed your credentials into its form, and want to know what each
field does, or why a trade was refused. If you installed from the command
line instead, see [[Configuration Reference]]; the `CAP_*` name next to each
field below is the matching command-line setting.

## Before you start

- **`uv` must be installed on your computer.** Claude Desktop does not install
  it for you. Install it from the official page:
  <https://docs.astral.sh/uv/getting-started/installation/>. Then quit and
  reopen Claude Desktop. If the extension will not start, see
  [[Troubleshooting FAQ]].
- **The bundle uses only what you type in its form.** No `.env` file and no
  other environment setting on your machine can change it.
- **It keeps its own state** (the daily order counter, trade previews, the
  login session) in `~/.config/capital-mcp/bundle-state.json`. This is a
  separate file from the one the command-line tool uses, so the two never
  share a counter.

## Open the form again

In Claude Desktop, open **Settings → Extensions**, pick the Capital.com
extension, and use its settings (Configure). Change a value, save, and
restart the extension if Claude Desktop asks you to.

## The form, field by field

| Field | What it does | Default | Command-line setting |
| --- | --- | --- | --- |
| **API key** | Your Capital.com API key (Capital.com: Settings > API integrations). | required | `CAP_API_KEY` |
| **Identifier** | The email address you log in to Capital.com with. | required | `CAP_IDENTIFIER` |
| **API key password** | The custom password you chose when you created the API key. It is not your login password. | required | `CAP_API_PASSWORD` |
| **Environment** | `demo` (practice account) or `live` (**real money**). Type exactly one of those two words. Start with `demo`. | `demo` | `CAP_ENV` |
| **Allow trading** | Off by default. Trading stays off until this is on **and** Allowed EPICs is set. | off | `CAP_ALLOW_TRADING` |
| **Allowed EPICs** | The markets trading may touch: a comma-separated list of EPICs (for example `EURUSD,GOLD`), or `ALL`. Empty means none. | empty | `CAP_ALLOWED_EPICS` |
| **Live streaming** | Streams live prices and candles and watches price alerts. Read-only. On by default; turn it off if you only want request-and-answer data. | on | `CAP_WS_ENABLED` |
| **Max orders per day** | (advanced) The most orders this install may place per day. | see below | `CAP_MAX_ORDERS_PER_DAY` |
| **Max order size** | (advanced) The largest size of a single order. It sets the limit for positions and for working orders. | see below | `CAP_MAX_POSITION_SIZE` and `CAP_MAX_WORKING_ORDER_SIZE` |
| **Max open positions** | (advanced) The most positions you may hold open at once. | see below | `CAP_MAX_OPEN_POSITIONS` |
| **Default account ID** | (advanced) The Capital.com account to use when a tool is not given one. Empty uses your account's own default. | empty | `CAP_DEFAULT_ACCOUNT_ID` |

If you turn on **Allow trading** and leave **Allowed EPICs** empty, the
extension does not start. It says
`CAP_ALLOW_TRADING is true but CAP_ALLOWED_EPICS is empty`.<!-- SDK-0.8 -->
Fill in Allowed EPICs (or turn Allow trading off) and save.

## Limits and how to change them

The four advanced fields are safety limits. **Leave them empty to get the
default for your environment.** If you type a value, your value always wins.

| Limit | Demo default | Live default |
| --- | --- | --- |
| Orders per day<!-- SDK-0.8 --> | 200 | 20 |
| Open positions<!-- SDK-0.8 --> | 10 | 3 |
| Order size<!-- SDK-0.8 --> | up to 100000 | 1.0 |

> ⚠️ **On a live account these limits protect real money.** Raising one raises
> your real-money risk. Raise a live limit only if you understand what a
> larger size, or more orders, can cost you.

Good to know:

- **Sizes depend on the market.** FX sizes are in **units**: for example the
  EURUSD minimum is 100. Crypto and gold sizes are fractions (for example
  `0.01`).
- **The daily counter resets at 00:00 UTC**, not at your local midnight.
- **Working orders do not count** toward the open-position limit. Only open
  positions do.

### Refusal messages

These are the messages you can meet, quoted exactly.

**`Daily order limit reached (20)`**<!-- SDK-0.8 -->
You have placed as many orders today as the limit allows (the number in
brackets is your limit). In a preview this is the check `daily_order_limit`.
Wait until 00:00 UTC, or raise **Max orders per day** (`CAP_MAX_ORDERS_PER_DAY`).

**`Size 100.0 exceeds policy limit 1.0`**<!-- SDK-0.8 -->
The order is bigger than the largest size allowed. In a preview the check is
`max_position_size` (for a position) or `max_working_order_size` (for a
working order). Send a smaller size, or raise **Max order size**
(`CAP_MAX_POSITION_SIZE` and `CAP_MAX_WORKING_ORDER_SIZE`). On live, the
default of 1.0 is deliberately small.

**`RISK_LIMIT: Open position limit reached (3/3). Close a position or raise CAP_MAX_OPEN_POSITIONS.`**<!-- SDK-0.8 -->
You already hold as many open positions as allowed (here 3 of 3). Close one,
or raise **Max open positions**. In the bundle there is no `CAP_MAX_OPEN_POSITIONS`
to set: use the form field.

**`WebSocket streaming is disabled. Set CAP_WS_ENABLED=true to enable.`**<!-- SDK-0.8 -->
A streaming tool was used while streaming is off. Turn on **Live streaming**
in the form. (Command line: `CAP_WS_ENABLED=true`.) In the bundle you never
set `CAP_WS_ENABLED` yourself.

**`Bundle setting "<Title>" must be a positive whole number.`**
A limit field holds something that is not a number, or is zero or negative.
The title in quotes names the field. **Max orders per day** and **Max open
positions** need a whole number such as `5`. **Max order size** says
`must be a positive number` instead, because it may be a decimal such as `0.5`.
Fix the value, or empty the field to get the default. The extension does not
start until this is fixed.

**`CAP_ALLOW_TRADING is true but CAP_ALLOWED_EPICS is empty`**<!-- SDK-0.8 -->
Allow trading is on, but no markets are allowed. Set **Allowed EPICs**, or turn
**Allow trading** off.

For the full list of error codes see [[Error Reference]]; for how trading is
gated, see [[Safety Model]].

## See also

- [[Installation and Setup]]
- [[Safety Model]]
- [[Troubleshooting FAQ]]
- [[Configuration Reference]]
