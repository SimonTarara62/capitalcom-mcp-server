This directory is the source of the unofficial Capital.com MCP install bundle (MCPB, `.mcpb`).
CI validates and packs it on every run; the publish workflow attaches it to each GitHub release.
It holds no credentials: the client prompts for them on install (`user_config`).
