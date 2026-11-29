# Roadmap

> ⚠️ **Unofficial & educational.** A community project, not affiliated with
> Capital.com. This roadmap shows direction, not promises or dates — priorities
> shift, and community input shapes them. Trading is risky; this is not
> financial advice.

This is a community-owned, open-source MCP server for the Capital.com Open API.
The guiding goals: make it **easy to install**, **safe by default**, and
**pleasant to contribute to**. Here is where it is heading.

## How versions work

Releases follow [Semantic Versioning](https://semver.org). A **minor** release
adds capability; a **patch** release fixes bugs or tidies up. Until 1.0.0 a
minor release may still change a default (always noted in the changelog); from
1.0.0 the [API stability](docs/api-stability.md) contract applies in full.

## Now — toward 1.0.0

- **0.4 — Catch up.** ✅ shipped. The `config` and `doctor --login` commands, the frozen,
  CI-enforced tool surface, and contributor docs. A follow-up patch documents
  the audit log, adds release provenance and a written threat model.
- **0.5 — One preview, one order.** ✅ shipped. A preview is consumed by its first
  execution, with a setting for what happens on a repeat.
- **0.6 — Current runtime.** ✅ shipped. FastMCP 4, Python 3.11–3.14, and read-only /
  changes-state annotations on every tool so clients can label them.
- **0.7 — Leaner responses.** ✅ shipped. Smaller default price history, a compact candle
  format, a shorter default stream duration, and the account (demo or live)
  shown on every trade preview and result.
- **0.8 — Easy install.** ✅ shipped. A one-click bundle, install links for popular
  clients, and a `setup --client` helper.
- **0.9 — Usable out of the box.** ✅ shipped. A bundle form with limits and
  streaming, higher demo limits (live unchanged), amend that keeps what you do not
  mention, stricter previews with clear refusals, and prices in the portfolio
  stream. The last release that changes a default.
- **1.0.0 — Freeze.** No new features: the stability contract takes full
  effect.

## Next — 1.x (additive only)

- **Safer trading.** A preview step for amend, close and cancel; optional human
  approval in the client before a trade executes; a fuller audit log.
- **Reliable orders.** A reconcile tool for "what happened to my order?" and
  structured "why was this blocked" errors.
- **Portfolio and sizing tools.** A one-call portfolio summary and a
  position-size calculator.
- **Journal and performance.** Trade-journal and performance reports from your
  account history.

## Later

- OS keychain support for credentials.
- A token for HTTP transport, refusing unprotected non-local binds.
- Demo/live configuration profiles and a Homebrew formula.
- A documented, TLS-fronted remote deployment and operational health checks.

## How to influence it

Open an issue describing your use case, pick up a
[good first issue](docs/good-first-issues.md), or start a discussion. Concrete
needs move items up; this list is a starting point, not a contract.
