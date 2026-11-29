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
   after step 7).
4. Bump the version in `pyproject.toml`, `capital_mcp/__init__.py`,
   `server.json` (two places), the pinned examples in `README.md` and
   `wiki/`, and, for a minor or major release, the Supported versions table in
   `SECURITY.md`. `pytest tests/test_release_consistency.py` lists anything missed.
5. Move the `## [Unreleased]` entries in `CHANGELOG.md` under
   `## [X.Y.Z] - YYYY-MM-DD` and leave an empty `## [Unreleased]` above it.
6. Build the wheel (`python -m build`), install it into a fresh virtual
   environment and run `capitalcom-mcp doctor`.

## Release

7. Merge to `main` and wait for CI, including the end-to-end job, to go green.
8. **Glama, before publishing:** Glama builds from the checked-out source
   (build step `uv venv /opt/capvenv && uv pip install --python /opt/capvenv/bin/python .`),
   so there is no version to edit. `ci/glama-repro.Dockerfile` builds the same
   way. Do not press "Build & Release": Glama's Auto-Release builds on every
   GitHub Release, and a manual press creates a second, wrongly numbered release.
9. Publish a GitHub Release with the tag `vX.Y.Z`. The publish workflow uploads
   to PyPI and then updates the MCP Registry.

## After the release

10. PyPI shows the version; `uvx capitalcom-mcp==X.Y.Z doctor` runs in a clean
    shell; the MCP Registry lists it as latest
    (`https://registry.modelcontextprotocol.io/v0/servers?search=capitalcom-mcp-server`).
11. `make wiki-publish` — only now, so the wiki never describes an unreleased
    version.
12. **Glama, after publishing:** the Releases page in the Glama admin shows the
    new version with a passing build test. If the automatic build ran before
    PyPI had the package and failed, use "Build" on the Dockerfile page to
    retry. The version label Glama shows is its own counter and can differ from
    the package version.
13. Spot-check the directories that follow the registry or scrape the
    repository (PulseMCP, mcpmarket). The awesome-mcp-servers entry carries no
    version and needs nothing.
