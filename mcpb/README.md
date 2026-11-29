This directory is the source of the unofficial Capital.com MCP install bundle (MCPB, `.mcpb`).
CI validates and packs it on every run; the publish workflow attaches it to each GitHub release.
It holds no credentials: the client prompts for them on install (`user_config`).

The install form also sets live streaming, optional limits (orders per day, order size, open positions) and a default account. Empty limits use the server's environment defaults; a form problem (a value that is not a positive number, or trading on with no allowed markets) does not stop the server: trading stays off and every tool answers with CONFIG_INVALID and a message naming the field.

How settings reach the server: the form values arrive under bundle-only names (`CAP_MCPB_*`). The start script reads only those, discards every `CAP_*` / `CAPCTL_*` variable found in the environment (ambient settings can never apply, even if the client omits a form key), and then sets the server's own variables from the parsed form values. `CAP_ENV_FILE` points at an empty file so no env file is read, and the bundle keeps its own private state file at `~/.config/capital-mcp/bundle-state.json`. Documentation: https://github.com/SimonTarara62/capitalcom-mcp-server/wiki/Bundle-Settings
