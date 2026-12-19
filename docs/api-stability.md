# API stability

> ⚠️ **Unofficial & educational.** This is a community project, not affiliated
> with Capital.com. This page is a promise about how the **MCP tool surface**
> evolves so you can build on it safely.

This server exposes a fixed surface: **42 tools**, **4 resources**, and **7
guided prompts**. That surface is the contract.

## What "stable" guarantees

Within a given **major** version (e.g. all of `1.x`):

- **Tool names do not change** and are not removed.
- **Tool semantics do not silently change** — what a tool does stays what it did.
- **Existing parameters** keep their name, type, and meaning. Defaults are not
  changed in a way that alters behavior.
- **Resource URIs and prompt names** are likewise stable.

Allowed **without** a major bump (additive, backward-compatible):

- Adding a **new** tool, resource, or prompt.
- Adding a **new optional** parameter (with a default) to an existing tool.

Requires a **major** bump:

- Renaming or removing a tool/resource/prompt, renaming a parameter, or
  changing a parameter's type or a default's behavior. Such a change ships with
  a **deprecation alias** where feasible (the old name keeps working for one
  major and emits a deprecation note) and is always recorded in
  [CHANGELOG.md](../CHANGELOG.md).

**Scope.** This contract covers the **shape of the interface**: tool, resource,
and prompt **names**; each tool's **input parameters** (names, types, and
defaults); and each prompt's **arguments** (names and whether they are
required). It does **not** freeze the *values* or shape of data returned from
the live Capital.com API — those reflect the upstream API — nor the exact
*wording* of human-readable descriptions, which may be refined without a major
bump.

## Also covered

Beyond the tool surface, these are held stable within a major version:

- **Error codes.** A code a client can receive (`TRADING_DISABLED`,
  `PREVIEW_EXPIRED`, `INVALID_REQUEST`, and the rest of the
  [Error Reference](../wiki/Error-Reference.md)) is not renamed or removed. New
  codes may be added. Message text may change, so match on the code.
- **Settings.** The **names** of the `CAP_*` environment variables. Their
  meaning is documented in the generated
  [Configuration Reference](../wiki/Configuration-Reference.md) but no test
  enforces it. `CAP_REQUIRE_EXPLICIT_CONFIRM=false` stays available; it removes
  the `confirm=true` requirement for **every** state-changing tool and is at
  your own risk.
- **Command line.** The snapshot freezes the subcommand names (`run`, `init`,
  `doctor`, `config`, `setup`), their option strings, and the `--client` and
  `--transport` choices. Separately,
  `tests/test_client_setup.py::test_default_paths` (the workspace-path test)
  pins that `setup --client vscode` targets the workspace file
  `.vscode/mcp.json`.
- **Credentials lookup order.** Values in the process environment and the
  `CAP_*_CMD` commands take precedence over any file (the environment beats a
  command, a command beats a file). Among files the order is `CAP_ENV_FILE`,
  then `./.env` in the working directory, then the file `capitalcom-mcp init`
  writes (`~/.config/capital-mcp/.env`), then the SDK default
  (`~/.config/capital-cli/.env`). This project's tests enforce the choice among
  `CAP_ENV_FILE`, `./.env` and the `init` file; the environment/command
  precedence and the SDK default file are the SDK's own behaviour within the
  pinned `capitalcom-cli` range.
- **Result keys the server adds.** The snake_case keys this server puts in
  results (for example `account`, `position_deal_id`, `amend_request`, the
  `cap://risk-policy` fields and the `cap_stream_*` envelope keys such as
  `status`, `ticks` or `snapshots`) are not renamed or removed within a major
  version; new keys may be added. Keys inside the broker's own data (camelCase,
  such as `dealReference`) follow Capital.com.

Some frozen error codes and settings come from the SDK, so the
`capitalcom-cli` dependency stays pinned to a range that honours them
(`capitalcom-cli>=0.8.2,<0.9` since 0.9.3). The error code `RATE_LIMITED`
(the broker's HTTP 429) was added in 0.9.1; codes are only added, never removed.

## Not covered

- **The bundle's internal variables.** `CAP_MCPB_*` and
  `CAPITALCOM_MCP_BUNDLE*` are internal to the bundle and may change in any
  release; set the form fields instead.
- **The MCPB bundle.** Its format is still experimental upstream. It is
  provided as a convenience and may change or be withdrawn in a minor release.
- **Data returned by the broker.** Values and shapes come from Capital.com.
- **Description wording.** Tool and parameter descriptions may be improved in
  any release.

## Before 1.0.0

The project is still on `0.x`. The guarantees above take **full effect at
1.0.0**. Until then:

- Tool, resource, prompt and parameter **names** are already held stable and
  enforced by the snapshot test.
- A **minor** release (`0.x.0`) may still change a parameter's default or a
  tool's default behavior. Every such change is listed under **Changed** in
  [CHANGELOG.md](../CHANGELOG.md).
- A **patch** release (`0.x.y`) changes behavior only to fix a bug.
- 0.9.0 carries the last planned default changes before 1.0.0.
- Tool and parameter descriptions are documentation and may be improved in any release.

If you depend on exact behavior today, pin the exact version — see "Pinning"
below.

## How it is enforced

The surface is locked by an automated snapshot
(`tests/snapshots/api_surface.json`, checked by
`tests/test_api_surface_snapshot.py`) that runs in the offline test suite. Any
accidental change to a tool schema, resource URI, or prompt argument **fails
CI** until either reverted or explicitly re-frozen with a CHANGELOG entry.

Error codes and the command line are guarded by two **superset** snapshots,
which differ from the exact-match API snapshot: additions are allowed, but a
removal or rename fails CI and needs a major version.

- `tests/test_error_code_snapshot.py::test_error_codes_are_a_superset_of_the_snapshot`
  (`tests/snapshots/error_codes.json`)
- `tests/test_cli_surface_snapshot.py::test_cli_surface_is_a_superset_of_the_snapshot`
  (`tests/snapshots/cli_surface.json`)

The `CAP_*` setting names are guarded by a third superset snapshot:
`tests/test_settings_snapshot.py::test_settings_are_a_superset_of_the_snapshot`
(`tests/snapshots/settings.json`); the generated
[Configuration Reference](../wiki/Configuration-Reference.md) lists them.
`make snapshot` regenerates all three, only ever adding entries.

The choice among `CAP_ENV_FILE`, `./.env` and the `init` file is pinned by the
resolver tests in `tests/test_cli.py`: `test_default_env_applied_when_nothing_else_set`,
`test_default_env_not_set_when_file_missing`,
`test_explicit_cap_env_file_wins`,
`test_empty_file_in_cap_env_file_is_left_alone`,
`test_local_dotenv_wins_over_default`,
`test_doctor_and_config_find_the_init_file` and
`test_run_applies_the_same_resolution`.

Tool titles and annotations (read-only, destructive, idempotent and open-world hints) are part of the snapshot; they describe the tool and may be corrected in a minor release.

## The one naming exception

Every tool is prefixed `cap_` **except** `search` and `fetch`. Those two
implement the ChatGPT Deep Research connector contract, which requires those
exact names; they are intentionally unprefixed and read-only.

## Pinning

Stability is a promise about *major* versions. To pin against *any* change at
all (including additive ones), pin the exact package version — see the README's
"Pinning for production / real-money use".
