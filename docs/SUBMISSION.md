# Submission checklist

## ETHGlobal Agentic Markets (Continuity Track) — December 2026

D/Accord is entered as a pre-existing project under the Continuity
Track. Disclosures required by the ETHGlobal rules:

- **What existed before the hackathon:** the complete plugin (status
  characters, evidence-based tool/agent ranking, opt-in guard), developed
  during November 2026 as "Rariflat", with full git history in this
  repository. Prior-state baseline commit:
  `3008a9de31b1812647f20a37e5bbe6efa6692b31` (1 December 2026).
- **Pre-event preparation (1 December 2026, before the window):** the
  D/Accord rebrand and Ethereum wallet module v1, followed the same
  day by the x402 payment module (`x402_payments.py`:
  `daccord_x402_status`, `daccord_x402_fetch`), released together as
  v2.2.0. Disclosed as
  preparation, not as in-window work.
- **In-window work (3–10 December 2026):** recorded, dated, in
  [CHANGELOG.md](../CHANGELOG.md) and in the commit history. Only that
  work is presented as developed during the event.
- **Live site:** https://daccord-teal.vercel.app — the project's static
  landing page, created 1 December 2026 as pre-event preparation.

### AI assistance disclosure

The 1 December 2026 rebrand, the Ethereum wallet module, and the x402
payment module were built
with an AI coding assistant (Muse) under the project owner's direction
and review. Parts it touched: the identifier rename across code,
manifests, tests, and documentation; the `eth_wallet.py` module and its
tool registration in `__init__.py`; the mocked-provider unit tests in
`tests/test_eth_wallet.py`; the `x402_payments.py` module, its tool
registration, and its mocked-HTTP unit tests in
`tests/test_x402_payments.py`; and the wallet, x402, and disclosure documentation
(`docs/ETH_WALLET.md`, `docs/X402.md`, `CHANGELOG.md`, and the hackathon sections of the
README and this file). Design decisions, safety model, and final review
are the owner's.

---

The remainder of this file is the earlier Hermes catalog contest
checklist, kept for provenance.

## Verify the plugin before publishing

- [x] Run `python -m pytest -q tests`, `node --test tests/desktop_event_contract.test.mjs`, `bash tests/test_install.sh`, and `git diff --check`.
- [x] Run `hermes plugins validate . --install-deps` and `hermes plugins doctor .` using Hermes `>=0.22.6`, against source SHA `770841abcf47ce831ef3d3035926862161034720`.
- [x] Confirm `plugin.yaml` capabilities match the registered tools and hooks (6 tools, 4 hooks).
- [ ] Test the optional Desktop pane in Hermes Desktop and capture a genuine screenshot for the catalog PR; unit tests alone do not prove live Desktop integration.
- [x] Push the finished source changes. The draft entry at `plugin-catalog/daccord.yaml` and immutable install instructions now pin the pushed 40-character source SHA above. Never pin an unpushed or older tree.

## Complete the contest entry

The local YAML file in this repository is only a draft. The required catalog PR must add one `plugin-catalog/daccord.yaml` file to the official [`NousResearch/hermes-agent`](https://github.com/NousResearch/hermes-agent) repository. It must pin the exact public source commit and include accurate capabilities and disclosure. A PR to this D/Accord repository does not satisfy that catalog requirement.

- [x] Update the existing catalog PR #151221 in `NousResearch/hermes-agent` to the exact pushed SHA and matching compatibility/disclosure metadata ([fork commit `78c6101eab`](https://github.com/wadezigh96/hermes-agent/commit/78c6101eab)).
- [ ] Add a genuine Hermes Desktop screenshot to PR #151221 after testing the live pane; contract tests are not a substitute for runtime evidence.
- [ ] Post a working demo video on X, keep it under 90 seconds, show the plugin operating, and tag `@NousResearch`.
- [ ] Submit both the official catalog PR link and the X demo link through the [hackathon entry form](https://form.typeform.com/to/FwJLvOln).
- [ ] Submit by **5:00 PM Eastern Time on November 11, 2026**, per the [official announcement](https://x.com/NousResearch/status/2118094256438936062).

The [demo outline](DEMO.md) is designed to show usefulness, reliability, polish, and the plugin behavior judges need to see. Do not use a mock UI in place of the running plugin.
