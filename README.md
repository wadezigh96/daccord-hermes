# D/Accord 2.4.0 (formerly Rariflat)

D/Accord — defensive acceleration for the agent economy. It adds live status characters, evidence-based tool and Hermes/A2A agent ranking, observed completion metrics, and an **opt-in** failure-streak / repeated-call guard to Hermes Agent. Since the D/Accord rebrand, plugin and tool identifiers use the `daccord` prefix throughout — tool names, the `/daccord` command, environment variables, and storage paths; releases before the rebrand used the `rariflat` prefix.

It is designed to make tool activity easier to understand, help operators compare tools using observed outcomes, and surface repeated-call or failure patterns without silently taking over agent execution.

- [Agent ranking: Hermes + A2A, tiers, and live completion metrics](docs/AGENT_RANKING.md)

## ENS identity — daccord.eth

D/Accord's own identity is an ENS name: **daccord.eth**, registered on Sepolia in the
ENSv2 deployment (six years, through December 2032) and resolving to the operator
wallet. The shipped plugin verifies that pairing live, in both directions, and reports
`verified` — try it with `daccord_ens_verify` against any Sepolia ENS endpoint.

The demo agents hold their own names under it: **scout.daccord.eth** and
**herald.daccord.eth**, issued from daccord.eth's own ENSv2 subregistry, each resolving
to the operator wallet and verified live by the plugin (status `verified`).

The same verification is available to every ranked agent: an agent registers with an
`ens_name` and an `eth_address`, and D/Accord checks the claim on-chain instead of
trusting it — Ethereum mainnet through ENSv1, Sepolia through the ENSv2 Universal
Resolver with EIP-3668 CCIP-read lookups proven on-chain. Verification is read-only
and fail-closed, and the identity result is reported **alongside** the evidence score,
never inside it. Full design, setup, and the recorded live proof: [docs/ENS.md](docs/ENS.md).

## Problems D/Accord helps address

| Operational problem | How D/Accord helps | Important limitation |
|---|---|---|
| Tool calls are hard to follow in a busy agent session | Character reactions and an optional Desktop pane show tool activity and outcomes | The pane depends on Hermes Desktop and the supported plugin event bridge |
| Operators do not know which previously used tool may fit a task | `daccord_route` ranks observed tool names using task fit, reliability, rarity, and restraint, with measured values and an explanation | It recommends only; it does not dispatch work to agents, call the recommended tool, or guarantee the best result |
| Recommendation scores can be mistaken for certainty | The Desktop decision card shows the top choice, factor scores, and observed call counts; fewer than five calls are labeled as limited history | The threshold is an evidence cue, not a calibrated confidence estimate; new installations have little or no history |
| Reliability is difficult to compare from memory | Local success/use counts and failure streaks provide a lightweight evidence trail | Scores reflect only activity observed since D/Accord was installed and can be reset |
| Repeated identical calls can waste time or tokens | Optional loop detection can block a configured repeated-call pattern | Disabled unless explicitly enabled and configured; tune thresholds for the workflow |
| Repeated failures may cause an agent to retry without noticing a pattern | Optional failure-streak guard can block after a configured number of consecutive failures | Disabled by default; it is a simple guard, not a replacement for application-level retries, budgets, or human review |
| An agent may repeat an identical call without making progress | Optional repeated-call detection tracks safe fingerprints within a configurable time window and can block a loop | Disabled by default; thresholds must be explicitly configured and tested |

## How ranking works

The advisory router uses a weighted score:

- **Task fit — 40%:** overlap between task tokens and tokens learned from observed tool names and arguments.
- **Reliability — 25%:** observed successful calls divided by observed calls, with a neutral 50% starting value for an unseen tool.
- **Rarity — 20%:** less frequently used tools receive a higher rarity score.
- **Restraint — 15%:** fewer repeated identical calls receive a higher restraint score.

Each recommendation includes the measured factor values, use/repeat counts, and a human-readable reason. The optional Desktop decision card shows the top recommendation and alternatives using aggregate fields only; its route event omits raw task text, tool arguments, and the reason string. It labels tools with fewer than five observed calls as limited history; this is not a statistical confidence claim. New installations have little or no history, so recommendations become more informative as the user works.

**Router boundary:** `daccord_route` returns ranked names of tools observed by its hooks and `dispatches_to_agent: false`. It does not index installed skills, route a task to another agent, invoke tools, or execute a plan.

## Quick start

### 1. Requirements

- A working Hermes Agent installation with plugin support.
- Python available in the Hermes environment.
- For the optional Desktop pane: a Hermes Desktop build that supports the official plugin SDK and event bridge.

### 2. Install D/Accord

The D/Accord catalog entry has been merged, but the upstream Hermes catalog currently pins an older revision that declares only three tools and two hooks. The current branch contains eight tools and four hooks. Until a separate SHA-bump PR is reviewed and merged upstream, install this exact branch commit as a custom source:

```bash
hermes plugins install wadezigh96/daccord-hermes --ref 3813f9526704678f2a2e13f14c194b65e610ae63
```

The `--ref` value is the immutable 40-character SHA for the exact plugin source revision that passed the branch test suite and official Hermes validation. This is a custom Git install, not a catalog-provenance install; review the source and accept Hermes' normal install/enable prompts. The command uses Hermes' documented Git installation flow and does not request automatic enablement. Review and accept any dependency-consent prompt shown by Hermes. Enable the plugin separately only after reviewing its configuration and deciding to activate it. For future source changes, update this pin only after the exact commit has passed tests and Hermes validation. Users installing by catalog name will receive the upstream catalog's currently reviewed older pin until its separate SHA-bump PR is merged.

### 3. Validate the plugin

From the D/Accord plugin directory, run:

```bash
python -m pytest -q tests
hermes plugins validate . --install-deps
hermes plugins doctor .
```

The test suite checks ranking, measured rarity/restraint behavior, safe fingerprinting, guard behavior, and other plugin logic. Validation against an installed Hermes CLI checks compatibility with that installation. A passing unit test suite alone does not prove that a particular Desktop runtime is connected.

### 4. Start using it

After Hermes loads the plugin:

- Use the Hermes plugin/tool interface to call `daccord_status` and inspect tracked tools and guard status.
- Call `daccord_route` with a task description to receive advisory recommendations.
- Use the `/daccord` command to view local reliability status.
- Optionally, configure the Ethereum wallet tools and call `daccord_eth_status` to see the agent wallet's chain and balance (see section 7).
- Make ordinary tool calls. D/Accord learns from observed `pre_tool_call` and `post_tool_call` events; it does not have historical data from before installation.

Example task for the recommendation tool:

```json
{
  "task": "Find the official documentation for Python asyncio and summarize the key usage examples"
}
```

Example response fields include:

For backward compatibility, `router_type` and the result key `skill` retain their historical names; values in `skill` are names of observed tools, not installed skill-catalog entries.

```json
{
  "router_type": "tool_skill_recommender",
  "dispatches_to_agent": false,
  "best": "web_search",
  "recommended": [
    {
      "skill": "web_search",
      "score": 74.2,
      "task_match_score": 80.0,
      "reliability": 90.0,
      "rarity": 35.0,
      "restraint": 100.0,
      "reason": "..."
    }
  ]
}
```

The values above are illustrative only; actual results depend on locally observed history.

### 5. Enable the optional guard only when ready

The guard is **off by default**. Enable or disable it from the command:

```text
/daccord guard on
/daccord guard off
```

Or configure it before starting Hermes:

```bash
export DACCORD_GUARD=1
export DACCORD_FAIL_STREAK=3
export DACCORD_COOLDOWN=30
export DACCORD_LOOP_REPEAT=3
export DACCORD_LOOP_WINDOW=30
```

- `DACCORD_FAIL_STREAK`: consecutive failures before the failure-streak guard blocks (default: 3).
- `DACCORD_COOLDOWN`: seconds before a failure-streak lockout can recover; `0` resets the streak immediately on the next call (default: 30).
- `DACCORD_LOOP_REPEAT`: repeated identical calls required for loop protection; `0` disables loop detection (default: 0).
- `DACCORD_LOOP_WINDOW`: repeated-call observation window in seconds (default: 30).
- `DACCORD_LEARN_ARGS=0`: disable learning task tokens from tool arguments (default: enabled).
- `DACCORD_DATA_DIR`: optional directory override for local score storage.
- `DACCORD_VERBOSE=1`: enable character logs.

The `/daccord guard on/off` choice is saved locally and survives restarts; an explicitly set `DACCORD_GUARD` environment variable takes precedence at startup. Start with conservative thresholds and test in a non-critical workflow. The guard is a lightweight safeguard, not a substitute for tool-level permissions, rate limits, idempotency, or operator approval.

### 6. Optional Desktop pane

The Desktop UI is provided in `desktop/plugin.js` and listens for the plugin event bridge. It displays the latest tool activity, a short recent history, and a route decision card when `daccord_route` is called. The card shows the top recommendation, alternatives, score factors, and evidence counts. It requires a compatible Hermes Desktop runtime; command-line tests of the event contract do not by themselves prove live Desktop integration.

### 7. Optional Ethereum wallet tools

Two tools give the agent a small, operator-gated Ethereum wallet: `daccord_eth_status` (address, chain, balance) and `daccord_eth_send` (plain ETH transfers, in wei). They are off by default and configured only through environment variables — the key is never stored by the plugin, sending requires an explicit enable flag plus a per-transaction cap, and the default chain is Sepolia testnet. The `web3` package is an optional dependency; without it the plugin works normally and these tools report unavailable. Full setup and the safety model: [docs/ETH_WALLET.md](docs/ETH_WALLET.md).

### 8. Optional x402 payment tools

Two tools let the agent pay for HTTP resources that charge per call under the [x402](https://www.x402.org) protocol: `daccord_x402_status` (payer address, network, cap, USDC balance) and `daccord_x402_fetch` (fetch a URL; if the server answers `402 Payment Required`, sign an EIP-3009 USDC payment under the operator's guards and retry once with the `X-PAYMENT` header). Paying is off by default and configured only through environment variables — it reuses the Ethereum wallet key, requires an explicit enable flag plus a per-payment cap in USDC, refuses any 402 whose network differs from the configured one, and defaults to Base Sepolia testnet (Base mainnet only when explicitly selected). Signing uses `eth_account`, which ships with the optional `web3` package; without it the plugin works normally and payments report unavailable. Full setup and the safety model: [docs/X402.md](docs/X402.md).

### 9. Optional ENS identity verification

Registered agents can claim an ENS identity — an `ens_name` such as `agent.eth` and/or an `eth_address` — and D/Accord verifies the claim against the Ethereum Name Service instead of trusting it: `daccord_ens_verify` resolves a name to its address and reverse-resolves an address to its primary name (trusted only when it forward-resolves back), returning `verified`, `mismatch`, `resolved`, or `unresolved`. Ranking summaries carry the result as an advisory `identity` signal alongside — never inside — the performance score. Verification is read-only, off unless the operator sets `DACCORD_ENS_RPC_URL`, and routed by the endpoint's actual chain: Ethereum mainnet resolves through the classic ENS registry (ENSv1), Sepolia through the ENSv2 Universal Resolver with EIP-3668 CCIP-read support, and any other chain reports `unresolved`. It is fail-closed on every error, including gateway and proof failures on the CCIP-read path. It uses the same optional `web3` package as the wallet tools; without it the plugin works normally and ENS reports unavailable. Full setup and the safety model: [docs/ENS.md](docs/ENS.md).

## Data handling and reset

- Scores are stored locally at `<active HERMES_HOME>/plugin-data/daccord/scores.json` through Hermes' profile-aware `plugin_data_dir()` API, unless `DACCORD_DATA_DIR` is set.
- Tool arguments are inspected in memory to learn non-secret task tokens and build repeated-call fingerprints.
- Credential-like fields and recognized inline secret patterns are filtered before token learning and fingerprinting. No raw arguments or credentials are intentionally persisted.
- Set `DACCORD_LEARN_ARGS=0` to disable argument-token learning; repeated-call fingerprints remain local and continue to exclude recognized credential fields.
- The core scoring, routing, and guard features do not initiate network requests, telemetry, or subprocess execution. The only exceptions are the optional Ethereum wallet tools (section 7), the x402 payment tools (section 8), and ENS identity verification (section 9): when an operator configures them, the wallet tools contact the single configured RPC endpoint, `daccord_x402_fetch` contacts the URL it is asked to fetch (and the configured Base RPC endpoint for balance reporting), and ENS verification contacts only the single configured RPC endpoint (Ethereum mainnet or Sepolia; on Sepolia, a resolver may additionally direct a read-only CCIP-read request to its own gateway), only when an agent with a claimed ENS identity is ranked or `daccord_ens_verify` is called; they are inactive otherwise.
- Review your own tool payloads and environment before enabling plugins; pattern-based redaction cannot guarantee detection of every possible secret format.
- Clear learned scores with:

```text
/daccord reset
```

Resetting removes the local learned history, so recommendations start learning again.

## Troubleshooting

- **No recommendations:** make some ordinary tool calls first; D/Accord needs observed history.
- **Recommendations seem weak:** provide a more specific task description and allow more representative calls to accumulate.
- **Guard blocks too often:** turn it off with `/daccord guard off`, then raise `DACCORD_FAIL_STREAK` or `DACCORD_LOOP_REPEAT` before re-enabling.
- **Desktop pane is empty:** confirm your Desktop version supports the plugin SDK/event bridge and that the plugin is loaded. The pane is optional; core CLI/plugin tools can work without it.
- **Validation fails:** check the Hermes version, run `hermes plugins validate . --install-deps`, and inspect the full error output before changing the manifest.

## Development and tests

```bash
python -m pytest -q tests
node --test tests/desktop_event_contract.test.mjs
git diff --check
hermes plugins validate . --install-deps
hermes plugins doctor .
```

Run `hermes plugins doctor .` in the plugin directory for Hermes runtime-contract diagnostics. CI tests and manifest validation are useful checks, but do not replace a manual end-to-end test on the target Hermes Desktop version.

## ETHGlobal Agentic Markets — Continuity Track disclosure

D/Accord is a pre-existing project, entered in ETHGlobal Agentic Markets
(3–10 December 2026) under the Continuity Track. In line with the
ETHGlobal rules for continuity submissions, what existed before the event
and what is new are documented separately and honestly:

- **Prior state baseline:** commit
  `3008a9de31b1812647f20a37e5bbe6efa6692b31` (1 December 2026) — the
  project at the completion of its rebrand, with its full earlier history
  (as Rariflat, from November 2026) intact in this repository's git log.
- **Pre-event preparation (1 December 2026, before the event window):**
  the rebrand from Rariflat to D/Accord (repository, plugin identifiers,
  docs) and Ethereum wallet module v1 (`daccord_eth_status`,
  `daccord_eth_send`), followed the same day by the x402 payment module
  (`daccord_x402_status`, `daccord_x402_fetch`, released as v2.2.0).
  This work landed before the hackathon window and
  is **not** presented as work developed during the event.
- **In-window work (3–10 December 2026):** the substantive extension
  developed during the event will be recorded, dated, in
  [CHANGELOG.md](CHANGELOG.md) under its event-window section, and in
  this repository's commit history.
- **AI assistance:** the rebrand, the Ethereum wallet module, and the
  x402 payment module were
  built with an AI coding assistant (Muse) under the project owner's
  direction; the full disclosure is in
  [docs/SUBMISSION.md](docs/SUBMISSION.md#ai-assistance-disclosure).

## Project scope

D/Accord is an observability, local scoring, recommendation, and optional guard plugin. It is not an autonomous multi-agent dispatcher, does not guarantee performance improvements, and does not replace human oversight.
