This directory is the source of the unofficial Capital.com MCP install bundle (MCPB, `.mcpb`).
CI validates and packs it on every run; the publish workflow attaches it to each GitHub release.
It holds no credentials: the client prompts for them on install (`user_config`).

The install form also sets live streaming, optional limits (orders per day, order size, open positions) and a default account. Empty limits use the server's environment defaults; a value that is not a positive number stops the server with a message naming the field. The bundle reads its settings only from this form (no ambient `CAP_*` / `CAPCTL_*` variables) and keeps its own private state file at `~/.config/capital-mcp/bundle-state.json`. Documentation: https://github.com/SimonTarara62/capitalcom-mcp-server/wiki/Bundle-Settings
