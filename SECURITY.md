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

Releases are published from GitHub Actions through PyPI Trusted Publishing: no
long-lived upload token exists, and the publisher is restricted to this
repository's `publish.yml` workflow in its `pypi` environment. PyPI attaches a
provenance attestation to each release file; it is shown under "Verified
details" on the project's PyPI page and links the file to the commit and
workflow run that built it.
