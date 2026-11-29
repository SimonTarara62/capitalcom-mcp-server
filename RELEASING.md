# Releasing

> ⚠️ **Unofficial & educational.** A community project, not affiliated with
> Capital.com.

Maintainer checklist. Merging to `main` publishes nothing; publishing a GitHub
Release does.

## Which number?

| Bump | When |
|---|---|
| **Major** | Anything [API stability](docs/api-stability.md) forbids within a major. |
| **Minor** | A new tool, optional parameter, prompt, resource, CLI command or setting; dropping a Python version; raising a dependency's major version. Before 1.0.0 only: changing a default. |
| **Patch** | Bug fixes, documentation, packaging, CI. |

## Before the release

1. `make check` is green on every supported Python.
2. `make wiki` then `make wiki-check`.
3. The full demo end-to-end suite is green locally
   (`CAP_MCP_E2E=1 pytest tests/e2e -m e2e -v`, DEMO account only) and in CI
   (the end-to-end job does not run on pull requests: trigger it manually on
   the release branch with the "Run workflow" button, or check it on `main`
   after step 7). The suite uses its own SDK state file, so it does not count
   against your daily order limit.
4. Bump the version in `pyproject.toml`, `capital_mcp/__init__.py`,
   `server.json` (two places), `mcpb/manifest.json`, the pin in
   `mcpb/pyproject.toml`, the pinned examples and install links in `README.md`
   and `wiki/` (regenerate the links with `capitalcom-mcp setup --client cursor --link`
   and `--client vscode --link`), and, for a minor or major release, the Supported versions table in
   `SECURITY.md`. `pytest tests/test_release_consistency.py` lists anything missed.
5. Move the `## [Unreleased]` entries in `CHANGELOG.md` under
   `## [X.Y.Z] - YYYY-MM-DD` and leave an empty `## [Unreleased]` above it.
6. Build the wheel (`python -m build`), install it into a fresh virtual
   environment and run `capitalcom-mcp doctor`.

## Release

7. Merge to `main` and wait for CI, including the end-to-end job, to go green.
8. **Glama, before publishing:** nothing to do. Glama builds from the checked-out
   source (build step `uv venv /opt/capvenv && uv pip install --python /opt/capvenv/bin/python .`),
   so there is no version to edit; `ci/glama-repro.Dockerfile` builds the same
   way and has no pin to edit.
9. Publish a GitHub Release with the tag `vX.Y.Z`. The publish workflow uploads
   to PyPI, updates the MCP Registry and attaches the `.mcpb` bundle.

## After the release

10. PyPI shows the version; `uvx capitalcom-mcp==X.Y.Z doctor` runs in a clean
    shell; the MCP Registry lists it as latest
    (`https://registry.modelcontextprotocol.io/v0/servers?search=capitalcom-mcp-server`).
11. The GitHub Release has the `capitalcom-mcp-vX.Y.Z.mcpb` asset (the
    `release-bundle` job).
    **If the bundle is missing:** in Actions open the publish run and choose
    "Re-run failed jobs" (this works for `pack-bundle` and `release-bundle`).
    If the tag's manifest version is wrong, pack locally from a fixed commit
    with `npx -y @anthropic-ai/mcpb@2.1.2 pack mcpb capitalcom-mcp-vX.Y.Z.mcpb`
    and attach it with
    `gh release upload vX.Y.Z capitalcom-mcp-vX.Y.Z.mcpb --clobber`. The PyPI
    job cannot be re-run once its files are uploaded: a version can be
    published only once.
12. `make wiki-publish` — only now, so the wiki never describes an unreleased
    version.
13. **Glama, after publishing the GitHub Release:** open the Glama admin page,
    Repository, "Sync Server". With Auto-Release on, Glama then builds the new
    commit and publishes the release with the right version and the GitHub
    notes within a few minutes; check it on the Releases page. Do not use
    "Build & Release" or the "Create Release" form: its version field is
    pre-filled with Glama's own guess.
14. Spot-check the directories that follow the registry or scrape the
    repository (PulseMCP, mcpmarket). The awesome-mcp-servers entry carries no
    version and needs nothing.
