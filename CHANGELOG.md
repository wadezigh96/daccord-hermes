# Changelog

Dated record of what changed and when. For the ETHGlobal Agentic Markets
Continuity Track entry, this file separates pre-existing work, pre-event
preparation, and work developed during the event window (3–10 December
2026). Commit hashes refer to this repository's public git history.

## Event window — ETHGlobal Agentic Markets, 3–10 December 2026

_Substantive in-window work will be recorded here, dated, as it lands.
Nothing in this section existed before the window opened._

## Pre-event preparation — 1 December 2026 (before the event window)

- Released **D/Accord v2.2.0**: added the x402 payment module
  (`x402_payments.py`) with `daccord_x402_status` and
  `daccord_x402_fetch` — an HTTP 402 pay-per-call client for the
  x402 `exact` scheme (EIP-3009 USDC authorization signed locally via
  EIP-712, paid retry with an `X-PAYMENT` header). Payments are
  disabled by default and refused before signing unless the operator
  sets the shared `DACCORD_ETH_PRIVATE_KEY`, `DACCORD_X402_ENABLED=true`,
  and a `DACCORD_X402_MAX_AMOUNT_USDC` per-payment cap; a requirement
  on any network other than the configured one is refused, and the
  default network is Base Sepolia testnet (Base mainnet only when
  explicitly selected). `eth_account` is a lazy optional dependency;
  HTTP and signing are fully mocked in `tests/test_x402_payments.py`.
  Documented in docs/X402.md and README section 8. This is still
  pre-event preparation, not in-window work.
- Released the rebrand and the Ethereum wallet module together as
  **D/Accord v2.1.0** (the prior state was 2.0.0): version bumped in
  the plugin manifest, the catalog draft, and the README, with a
  documentation finishing pass (the demo script now covers
  `daccord_eth_status`). This is still pre-event preparation, not
  in-window work.
- Rebranded the project from Rariflat to D/Accord: repository name,
  plugin and tool identifiers (`daccord_*` tools, `/daccord` command,
  `DACCORD_*` environment variables), Desktop pane, catalog draft, and
  documentation. No behavior changes. Baseline commit:
  `3008a9de31b1812647f20a37e5bbe6efa6692b31`.
- Added Ethereum wallet module v1: `daccord_eth_status` and
  `daccord_eth_send` (commit `57592c2`), with env-only configuration,
  triple-gated sends, Sepolia as the default chain, web3 as an optional
  dependency, mocked-provider unit tests, and docs/ETH_WALLET.md.
- This preparation landed before the hackathon window and is disclosed
  as such; it is not in-window work.

## Prior state — November 2026 (as Rariflat)

- Rariflat 2.0.0: live tool-call status characters, evidence-based tool
  ranking (task fit, reliability, rarity, restraint), Hermes/A2A agent
  ranking with observed completion metrics, and the opt-in
  failure-streak / repeated-call guard. Developed and published during
  November 2026; full history in the git log.
