# Changelog

Dated record of what changed and when. For the ETHGlobal Agentic Markets
Continuity Track entry, this file separates pre-existing work, pre-event
preparation, and work developed during the event window (3–10 December
2026). Commit hashes refer to this repository's public git history.

## Event window — ETHGlobal Agentic Markets, 3–10 December 2026

_Substantive in-window work will be recorded here, dated, as it lands.
Nothing in this section existed before the window opened._

- **4 December 2026 — ENSv2 resolution on Sepolia, released as
  v2.4.0.** The ENS identity module now routes by the configured
  endpoint's actual chain instead of accepting mainnet only: Ethereum
  mainnet still resolves through the classic ENS registry (ENSv1),
  while Sepolia — where ENS now runs the ENSv2 contracts and the
  legacy registry no longer sees new names — resolves through the
  ENSv2 Universal Resolver (ENSIP-10 `resolve(bytes, bytes)`) with
  full EIP-3668 CCIP-read handling for offchain resolvers (gateway
  round-trip plus the on-chain `resolveWithProof` callback, at most
  four round-trips, HTTPS-only, size-capped). Forward and reverse
  resolution both work on the Sepolia path; reverse reads the primary
  name through the same Universal Resolver and forward-confirms it,
  exactly as on mainnet. The Universal Resolver address
  (`0x24e1d8e068620b647ca097f961a61055f4f42d72`) was taken from the
  official ENS deployments page on 4 December 2026 and verified with
  `eth_getCode` before being trusted; it is a single named constant,
  and a future redeploy can only degrade Sepolia lookups to
  `unresolved`, never to a false `verified`. The public API and the
  four statuses are unchanged, and the path stays read-only and
  fail-closed — gateway errors, malformed responses, and failed proofs
  are `unresolved`. Supporting machinery (Keccak-256, namehash, a
  minimal ABI codec) is vendored in pure Python inside
  `ens_identity.py`, keeping the module stdlib-only at import time.
  Verified live against Sepolia on 4 December 2026: `daccord.eth`
  (registered through the ENSv2 app that day) resolves to its owner's
  address, `verify_identity` reports `verified`, and the address
  reverse-resolves to `daccord.eth`. Covered by
  `tests/test_ens_identity_v2.py` with a fully scripted fake Universal
  Resolver (including a stubbed OffchainLookup → gateway → proof
  round-trip; no network); documented in docs/ENS.md and README
  section 9. Developed during the event window.
- **4 December 2026 — ENS identity verification, released as v2.3.0.**
  New module `ens_identity.py` plus the `daccord_ens_verify` tool:
  agents registering with D/Accord may claim an ENS name
  (`ens_name`, e.g. `agent.eth`) and/or an Ethereum address
  (`eth_address`), and the claim is checked against the live ENS
  registry instead of being trusted — forward resolution of the name,
  and reverse resolution of the address whose primary name is only
  trusted when it forward-resolves back. Results (`verified`,
  `mismatch`, `resolved`, `unresolved`) appear in agent summaries and
  ranking output as an advisory `identity` signal alongside, never
  inside, the performance score; the ranking weights are unchanged.
  Verification is read-only (no keys, no transactions), off unless the
  operator sets `DACCORD_ENS_RPC_URL`, gated to Ethereum mainnet (any
  other chain reports `unresolved`), and fail-closed on every error.
  The registry itself stays network-free: the plugin injects the
  verifier, and claiming a different ENS identity resets an agent's
  observation history like any other identity change. Covered by
  `tests/test_ens_identity.py` with fully mocked ENS/provider fakes;
  documented in docs/ENS.md and README section 9. Developed during the
  event window.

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
