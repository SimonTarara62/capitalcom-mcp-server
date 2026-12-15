# Security Policy

> ⚠️ **Unofficial & educational.** A community project, not affiliated with
> Capital.com.

## Supported versions

The latest minor release line receives fixes.

| Version | Supported |
| ------- | --------- |
| 0.9.x   | ✅        |
| < 0.9   | ❌        |

0.5.x is the last line for Python 3.10 and receives no further updates.

## Reporting a vulnerability

**Please do not open public issues for security problems.** This project brokers
trading API credentials, so responsible disclosure matters.

- Use GitHub's **Report a vulnerability** button (Security → Advisories →
  Report a vulnerability) on this repository, **or**
- email the maintainer listed on the GitHub profile.

Please include reproduction steps and the affected version. We aim to acknowledge
reports within **5 business days** and to ship a fix or mitigation as quickly as
the severity warrants.

## Handling credentials safely

- This server never logs secrets and writes credential files with `0600`
  permissions.
- Always start on a **demo** account. Trading is disabled unless
  `CAP_ALLOW_TRADING=true` **and** the EPIC is allowlisted.
- Prefer the `CAP_*_CMD` secret-exec helpers or `CAP_ENV_FILE` over inline
  secrets in client configs.

## Tool stability

Tool **names** and their **semantics** are stable within a major version. An
existing tool's behavior will not silently change between releases: a change
that alters what a tool does ships as a **new tool name** or a documented
deprecation, and every such change is recorded in [CHANGELOG.md](CHANGELOG.md).
This protects MCP clients from "rug-pull" surprises where a trusted tool quietly
starts doing something different.

Until 1.0.0, a minor release may still change a default; every such change is
listed under **Changed** in the changelog. See "Before 1.0.0" in
[docs/api-stability.md](docs/api-stability.md).

To pin against any change at all, pin the exact package version (see the
README's "Pinning for production / real-money use" note).

The full policy — what is guaranteed within a major version, what is additive,
and how deprecations work — is documented in
[docs/api-stability.md](docs/api-stability.md) and enforced by an automated
API-surface snapshot test.

## Threat model

What this server defends against, and what it does not.

**Text from the market is untrusted.** Instrument names and
any other market or account text returned by the API reach the model as data. A model can still
be misled by it (prompt injection). The server's defence is that text alone
cannot trade: execution needs trading enabled, an allowlisted instrument, a
size within your limits, and an explicit confirmation (unless you turned off `CAP_REQUIRE_EXPLICIT_CONFIRM`)
— and these checks run in the server, not in the model. Account-preference
changes such as hedging mode need only the confirmation. Keep trading disabled unless you need it, keep
the allowlist short, and review previews before confirming.

**The model can set `confirm=true` itself.** Confirmation proves the call was
deliberate, not that a human approved it. Use your MCP client's own tool
approval prompts for anything that changes your account.

**Credentials.** The server never logs secrets and writes its credential file
with `0600` permissions. It cannot protect a credential file that other
software on your machine can read, or secrets pasted into a client config that
is synced or shared.

**HTTP transport has no authentication.** Anyone who can reach the port can use
your account through the server. Bind it to localhost, or put it behind a
reverse proxy that terminates TLS and authenticates callers. Never expose it
directly to the internet.

**Out of scope:** a compromised machine, a malicious MCP client, and the
broker's own systems.

## Release provenance

This section describes releases from 0.9.2. Earlier releases do not meet all of
these points.

- **A release starts only from a pushed version tag** (`vX.Y.Z`, or `vX.Y.ZrcN`
  for a release candidate). Tags that start with `v` cannot be moved or deleted.
- **Six release files have signed provenance**: the wheel, the source
  distribution, the Claude Desktop bundle, `requirements.txt`, the SBOM and
  `api_surface.json`. These are the files that `SHA256SUMS` lists. The
  provenance is a GitHub artifact attestation, signed with Sigstore, and it
  names the commit, the workflow and the tag that built the file. `SHA256SUMS`
  itself and the two signature bundles are not attested. The wheel and the
  bundle also have a signed SBOM, which lists what the lock pins.
- **PyPI gets the files through Trusted Publishing.** No upload token exists.
  The publisher is restricted to this repository's `publish.yml` workflow in
  its `pypi` environment, and PyPI attaches its own attestation to the wheel and
  the source distribution; it is shown under "Verified details" on the project's PyPI page.
- **The release waits for the maintainer's approval** in the `pypi` environment
  before anything is uploaded to PyPI.
- **A published release cannot be changed.** Its files and its tag are fixed
  after publication. Its title and notes can still be edited.
- **The bundle and `requirements.txt` come from a hash-pinned lock**, which is
  audited on every pull request. The SBOM lists what the lock pins. The wheel
  itself declares version ranges for its dependencies, not the lock; that is why
  the hash-pinned install of `requirements.txt` exists.
- **One CI leg runs an old `uv` on purpose.** It starts the bundle with the
  oldest `uv` the bundle supports (`ci/floor/uv.pin`), to show that it still
  starts. That version has published security advisories. The leg has a
  read-only token and no repository secrets, and installs only hash-pinned
  packages.

How to check these claims for a release you downloaded: see
[Verifying a release](#verifying-a-release).

### What these controls do not stop

- A credential that can push a tag and a change to a workflow file to this
  repository is enough to publish a GitHub release whose files pass checks 1
  to 4 of [Verifying a release](#verifying-a-release): the release workflow
  that runs is the one at the tagged commit. Only the upload to PyPI waits for
  the maintainer's approval. Someone with admin rights on the repository can
  also change the settings that these controls rest on.
- A plain `uvx capitalcom-mcp` resolves the newest dependencies that the
  package's version ranges allow. It does not use the lock. To install exactly
  the locked dependencies, use the release's `requirements.txt` (see
  [Verifying a release](#verifying-a-release) and the README's "Pinning" section).
- The PyPI upload action is pinned to a commit. At that commit it runs a
  prebuilt container image that it pulls from GitHub's container registry by a
  tag equal to that commit. The tag in a registry can be moved by whoever
  controls that registry namespace, so the commit pin fixes the action's code,
  not the image's bytes.

## Verifying a release

This applies to releases from 0.9.2. A release is checked by the same commands
that the release workflow runs on it after publishing (its `verify` job).

What a release holds (`X.Y.Z` is the version):

| File | What it is |
| --- | --- |
| `capitalcom_mcp-X.Y.Z-py3-none-any.whl` | The wheel that PyPI also serves. |
| `capitalcom_mcp-X.Y.Z.tar.gz` | The source distribution that PyPI also serves. |
| `capitalcom-mcp-vX.Y.Z.mcpb` | The Claude Desktop bundle. |
| `requirements.txt` | The package and its whole dependency tree, with a hash for every file, for `pip install --require-hashes`. |
| `sbom.cdx.json` | The SBOM: the dependencies in the lock, in CycloneDX format. |
| `api_surface.json` | The public surface of this version (tools, resources, prompts and their parameters), the file that the API-surface test checks. Compare it with the file of another version to see what changed; see [docs/api-stability.md](docs/api-stability.md). |
| `SHA256SUMS` | The SHA-256 sum of the six files above, one per line. |
| `provenance.sigstore.json`, `sbom.sigstore.json` | The signatures themselves. They are not listed in `SHA256SUMS`. |

You need GitHub CLI 2.81.0 or newer (the first version with `gh release verify`;
install it from <https://cli.github.com/>), signed in with `gh auth login`. Download the
release into a new, empty folder:

```bash
mkdir release-check && cd release-check
gh release download vX.Y.Z --repo SimonTarara62/capitalcom-mcp-server
```

**1. Checksums.** On Linux:

```bash
sha256sum --check SHA256SUMS
```

On macOS, `shasum` does the same:

```bash
shasum -a 256 -c SHA256SUMS
```

**2. Provenance of every file in `SHA256SUMS`.** Each command must end with
"Verification succeeded":

```bash
while read -r _ file; do
  gh attestation verify "$file" --repo SimonTarara62/capitalcom-mcp-server \
    --signer-workflow SimonTarara62/capitalcom-mcp-server/.github/workflows/publish.yml \
    --source-ref refs/tags/vX.Y.Z
done < SHA256SUMS
```

This checks that the file was built by `publish.yml` in this repository from
the tag `vX.Y.Z`, and that it has not changed since.

**3. The SBOM of the wheel and the bundle:**

```bash
for file in ./*.whl ./capitalcom-mcp-*.mcpb; do
  gh attestation verify "$file" --repo SimonTarara62/capitalcom-mcp-server \
    --signer-workflow SimonTarara62/capitalcom-mcp-server/.github/workflows/publish.yml \
    --source-ref refs/tags/vX.Y.Z \
    --predicate-type https://cyclonedx.org/bom
done
```

**4. The release and its bundle, as GitHub recorded them:**

```bash
gh release verify vX.Y.Z --repo SimonTarara62/capitalcom-mcp-server
gh release verify-asset vX.Y.Z ./capitalcom-mcp-*.mcpb --repo SimonTarara62/capitalcom-mcp-server
```

**5. The files on PyPI.** PyPI keeps its own attestation for the wheel and the
source distribution. Run the check from `pypi-attestations`, which you can start
with `uvx` or `pipx run`:

```bash
for file in ./*.whl ./*.tar.gz; do
  uvx pypi-attestations verify pypi \
    --repository https://github.com/SimonTarara62/capitalcom-mcp-server \
    "$file"
done
```

Given a local file, the command fetches PyPI's attestation for that file name
and checks it against the digest of the file you downloaded. A pass shows that
the wheel and the source distribution in the release are the files PyPI serves.
PyPI may need a moment to show the attestation of a new release.

**To install the locked dependencies**, check the files as above, then follow
the README's [Pinning](README.md#pinning-for-production--real-money-use)
section: `pip install --require-hashes -r requirements.txt` into a virtual
environment.

### What these checks do not show

- A passing check shows where a file came from and that it was not changed
  afterwards. It does not show that the code is safe.
- No independent security audit has been done.
- They do not show that the tagged commit is on `main`. The release workflow
  checks that for a final tag, but the check is part of the workflow at the
  tagged commit.
- The title and notes of a release stay editable after publication. Its files
  and its tag do not.
