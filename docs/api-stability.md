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

## Before 1.0.0

The project is still on `0.x`. The guarantees above take **full effect at
1.0.0**. Until then:

- Tool, resource, prompt and parameter **names** are already held stable and
  enforced by the snapshot test.
- A **minor** release (`0.x.0`) may still change a parameter's default or a
  tool's default behavior. Every such change is listed under **Changed** in
  [CHANGELOG.md](../CHANGELOG.md).
- A **patch** release (`0.x.y`) changes behavior only to fix a bug.
- 0.7.0 carries the last planned default changes before 1.0.0.
- Tool and parameter descriptions are documentation and may be improved in any release.

If you depend on exact behavior today, pin the exact version — see "Pinning"
below.

## How it is enforced

The surface is locked by an automated snapshot
(`tests/snapshots/api_surface.json`, checked by
`tests/test_api_surface_snapshot.py`) that runs in the offline test suite. Any
accidental change to a tool schema, resource URI, or prompt argument **fails
CI** until either reverted or explicitly re-frozen with a CHANGELOG entry.

Tool titles and annotations (read-only, destructive, idempotent and open-world hints) are part of the snapshot; they describe the tool and may be corrected in a minor release.

## The one naming exception

Every tool is prefixed `cap_` **except** `search` and `fetch`. Those two
implement the ChatGPT Deep Research connector contract, which requires those
exact names; they are intentionally unprefixed and read-only.

## Pinning

Stability is a promise about *major* versions. To pin against *any* change at
all (including additive ones), pin the exact package version — see the README's
"Pinning for production / real-money use".
