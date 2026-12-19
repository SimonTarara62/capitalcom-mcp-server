# Releasing

> ⚠️ **Unofficial & educational.** A community project, not affiliated with
> Capital.com.

Maintainer checklist. Merging to `main` publishes nothing. **Pushing a version
tag does.** The tag starts the release workflow (`.github/workflows/publish.yml`),
which builds the files, signs them, drafts the GitHub Release, waits for your
approval, uploads to PyPI, publishes the release, updates the MCP Registry
(final versions only) and then checks the published release.

**Do not create the release in the GitHub web interface**, neither before nor
after you push the tag. The workflow creates it. A release published by hand
makes the run stop ("already published"), and the version number is spent,
because the tag cannot be moved. A draft made by hand is not refused: the
workflow uploads its files into it and keeps the hand-written title and notes,
so do not make one either.

A tag is `vX.Y.Z` for a final release and `vX.Y.ZrcN` for a release candidate.
The workflow refuses a tag whose version differs from any version carrier, and
refuses a final tag that does not point at a commit on `main`.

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
   after the merge). The suite uses its own SDK state file, so it does not
   count against your daily order limit.
4. Bump the version in `pyproject.toml`, `capital_mcp/__init__.py`,
   `server.json` (two places), `mcpb/manifest.json`, the pinned examples and
   install links in `README.md`
   and `wiki/` (regenerate the links with `capitalcom-mcp setup --client cursor --link`
   and `--client vscode --link`), and, for a minor or major release, the Supported versions table in
   `SECURITY.md`. Then run `uv lock`, so that `uv.lock` states the new version
   too. `pytest tests/test_release_consistency.py` and `make lock-check` list
   anything missed.
5. Move the `## [Unreleased]` entries in `CHANGELOG.md` under
   `## [X.Y.Z] - YYYY-MM-DD` and leave an empty `## [Unreleased]` above it.
   The release notes are taken from this section.
6. Build the wheel (`python -m build`), install it into a fresh virtual
   environment and run `capitalcom-mcp doctor`.

## The release candidate

Run a candidate first when the release flow or the packaging changed. A
candidate goes through the whole workflow, to PyPI as a pre-release and to
GitHub as a pre-release that is never marked latest. It does not update the MCP
Registry.

1. On the release branch, make the bump of step 4 and the changelog entry of
   step 5 with the version `X.Y.ZrcN`, and run `uv lock`. The changelog section
   is named after `X.Y.Z`.
2. Push the branch, open a draft pull request for it and wait for CI to go
   green. CI runs on pull requests and on `main`; a pushed branch alone starts
   nothing.
3. Tag the commit and push the tag:

   ```bash
   git tag vX.Y.ZrcN
   git push origin vX.Y.ZrcN
   ```

4. Open the run in Actions. When the jobs before PyPI are green, the run waits
   in the `pypi` environment: choose **Review deployments**, tick `pypi` and
   choose **Approve and deploy**. Read the files in the draft release first if
   you want to.
5. When the run is green (the last job, `verify the published release`, checks
   the published files), check the release by hand with the commands in
   [SECURITY.md](SECURITY.md#verifying-a-release).
6. **Never merge a candidate version into `main`.** `main` always holds a final
   version number. Set the version back to `X.Y.Z` on the release branch in a
   new commit before you merge.

## Release

7. Set the version to `X.Y.Z` (if you ran a candidate), merge the release
   branch to `main` and wait for CI, including the end-to-end job, to go green.
8. **Glama, before publishing:** nothing to do. Glama builds from the checked-out
   source (build step `uv venv /opt/capvenv && uv pip install --python /opt/capvenv/bin/python .`),
   so there is no version to edit; `ci/glama-repro.Dockerfile` builds the same
   way and has no pin to edit.
9. Tag the merge commit on `main` and push the tag:

   ```bash
   git checkout main
   git pull
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

10. Approve the `pypi` deployment in the run, as for a candidate. This is the
    last point at which the release can still be stopped: until you approve,
    nothing has been uploaded to PyPI, and the GitHub Release is only a draft.
    Rejecting the deployment ends the run. It leaves the tag, the complete
    draft release and the attestations of its files; nothing is on PyPI or in
    the MCP Registry. To resume, use "Re-run failed jobs" in the same run and
    approve. To abandon, delete the draft release; the tag stays and cannot be
    moved, so no other commit can ever be released under this number.

## After the release

11. The run is green, including `publish to the MCP Registry` and
    `verify the published release`.
12. PyPI shows the version; `uvx capitalcom-mcp==X.Y.Z doctor` runs in a clean
    shell; the MCP Registry lists it as latest
    (`https://registry.modelcontextprotocol.io/v0/servers?search=capitalcom-mcp-server`).
13. The GitHub Release is published and holds all nine files:
    `capitalcom_mcp-X.Y.Z-py3-none-any.whl`, `capitalcom_mcp-X.Y.Z.tar.gz`,
    `capitalcom-mcp-vX.Y.Z.mcpb`, `requirements.txt`, `sbom.cdx.json`,
    `api_surface.json`, `SHA256SUMS`, `provenance.sigstore.json` and
    `sbom.sigstore.json`.
14. `make wiki-publish` — only now, so the wiki never describes an unreleased
    version.
15. **Glama, after publishing the GitHub Release:** open the Glama admin page,
    Repository, "Sync Server". With Auto-Release on, Glama then builds the new
    commit and publishes the release with the right version and the GitHub
    notes within a few minutes; check it on the Releases page. Do not use
    "Build & Release" or the "Create Release" form: its version field is
    pre-filled with Glama's own guess.
16. Spot-check the directories that follow the registry or scrape the
    repository (PulseMCP, mcpmarket). The awesome-mcp-servers entry carries no
    version and needs nothing.

## Recovery

Start from the run in Actions. What you may do depends on how far it got.

- **Use "Re-run failed jobs"**, never "Re-run all jobs". "Re-run failed jobs"
  builds nothing: it reuses the files of this run's latest build. As long as
  "Re-run all jobs" was never used, those are the files in the draft and, once
  PyPI has accepted them, the files PyPI holds. "Re-run all jobs" builds the
  files again, and the new files differ in their bytes.
- **Every re-run of the PyPI job asks for the approval again** in the `pypi`
  environment.
- **After "Re-run all jobs", the draft step stops** with "The files built in
  this attempt differ from the files already in the draft". The workflow never
  replaces a complete draft (one that holds `SHA256SUMS`) with different files,
  and the draft is not changed. What is left: the tag, which cannot be moved;
  the draft release with the original files; and, if an earlier attempt got as
  far as PyPI, some or all of the files of the version on PyPI. To tell the two
  cases apart, look at the project's page on PyPI for this version.
  1. **PyPI has no file of the version.** The version is not spent. Delete the
     draft release, then use "Re-run failed jobs": the draft step creates a new
     draft from the files of the latest build, which are the files the latest
     attest job signed, and the run continues to the approval. The attestations
     of the first build remain in the public log and belong to no release.
  2. **PyPI has any file of the version.** The version cannot be completed.
     Yank it on PyPI, delete the draft release, change nothing in place, and
     release the next patch version (or the next candidate number). Only in
     this case is the version number spent.
- **A failure before PyPI that needs a code change** means a new commit and a
  new tag. The failed tag stays where it is, and its number is not used again:
  the next attempt is the next patch version, or the next candidate number (`rc2` after a failed `rc1`).
  Delete the draft release of the failed tag if there is one.
- **A published file that turns out to be broken** is never replaced. Publish a
  new patch version. Published files and tags cannot be changed (see the
  repository settings below); only the title and notes of a release can be
  edited.

## Repository settings

These settings are the intended state. A later step applies them; items marked
**set after merge** are applied after the pull request that introduced this
flow has been merged. Re-create them from this list if the repository is ever
moved or reset.

- **Rule set "release tags".** Applies to tags that match `v*`. A pushed tag
  cannot be moved or deleted.
- **Rule set "main".** No force pushes and no deletion. Changes arrive by pull
  request (no number of approvals is required). Required checks: until the pull
  request that introduced this flow is merged, the four test jobs; afterwards
  `required checks` and `dependency review`.
- **Environment `pypi`.** A required reviewer (the maintainer) and a
  deployment rule that accepts only `v*` tags. This is the approval step before
  PyPI. The PyPI trusted publisher is registered for the workflow file
  `publish.yml` and this environment name; do not rename either.
- **Environment `mcp-registry`** (**set after merge**). A deployment rule that
  accepts only `v*` tags.
- **Actions policy** (**set after merge**). Actions must be pinned to a full
  commit. The allowed actions are the ones GitHub owns, plus
  `pypa/gh-action-pypi-publish` and `zizmorcore/zizmor-action`.
- **Immutable releases: on** (**set after merge, before the first release
  candidate**). The files and the tag of a published release can then not be
  changed. Its title and notes can.

## Bumping `mcp-publisher`

The MCP Registry job installs `mcp-publisher` from a fixed release and checks
its SHA-256. The version and the SHA-256 are two constants in
`.github/workflows/publish.yml` (`MCP_PUBLISHER_SHA256` and the version in the
download URL and step name). To bump it by hand, take the digest of the
`mcp-publisher_linux_amd64.tar.gz` asset from the release page of
`modelcontextprotocol/registry`, and change the version and the SHA-256
together, in one commit.
