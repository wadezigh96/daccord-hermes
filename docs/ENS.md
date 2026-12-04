# ENS identity verification (optional)

Agents and tools are increasingly identified by ENS names — a name like
`agent.eth` is a human-readable, ownable identity anchor on Ethereum.
D/Accord's ranking is built on observed evidence rather than declared
claims, and ENS verification extends that principle to identity: an
agent may *claim* an ENS name and an Ethereum address when it registers,
and D/Accord checks the claim against the live ENS registry instead of
taking it on faith.

- `daccord_ens_verify` — check one claimed identity directly.
- Agent registration accepts optional `ens_name` and `eth_address`
  fields; ranking summaries then carry an `identity` result next to the
  performance score.

## What it does

Given a claimed ENS name and/or address, the module
(`ens_identity.py`) performs, through web3.py's ENS support:

- **Forward resolution** — the ENS name is resolved to the address its
  owner has set.
- **Reverse resolution** — the address's primary ENS name is read back,
  and is only trusted when that name forward-resolves to the same
  address (anyone can point a name they control *at* an address in a
  reverse record claim; the forward check is what makes it evidence).

`verify_identity` reports one of four statuses:

| Status | Meaning |
|---|---|
| `verified` | The ENS name resolves to exactly the claimed address. |
| `mismatch` | The ENS name resolves to a *different* address — the claim is positively wrong. |
| `resolved` | Only one side was claimed and it checks out (the name resolves, or the address has a verified primary name). Weaker than `verified`. |
| `unresolved` | Anything else: not configured, wrong chain, unknown name, malformed claim, provider error. |

## Configuration

All configuration is read from the environment at call time. Nothing is
stored on disk by the plugin.

| Variable | Meaning |
|---|---|
| `DACCORD_ENS_RPC_URL` | Ethereum **mainnet** RPC endpoint used for ENS lookups. Unset means ENS verification is off — there is deliberately no default endpoint. |
| `DACCORD_ETH_RPC_URL` | Reused for ENS only when it is explicitly set and `DACCORD_ENS_RPC_URL` is not. The wallet module's Sepolia default is never inherited. |

```bash
export DACCORD_ENS_RPC_URL="https://your-mainnet-rpc.example"
```

The `web3` Python package is required, as with the wallet tools; it is
an optional dependency imported lazily, and without it the plugin loads
normally and ENS simply reports unavailable.

## Mainnet gate

ENS's canonical registry lives on Ethereum mainnet (chain id 1). Every
lookup first asks the provider which chain it is actually on and
refuses to resolve anywhere else: a Sepolia or other testnet endpoint
yields `unresolved` with an explanation, never a false `verified`.

## How it feeds agent ranking

Registration (`daccord_agent_register`) stores the claimed `ens_name`
and `eth_address` with the agent record; changing either counts as an
identity change, like changing the source or endpoint, and resets the
observation history. Summaries and `daccord_agent_rank` output include:

```json
{
  "ens_name": "agent.eth",
  "eth_address": "0x1111111111111111111111111111111111111111",
  "identity": {"status": "verified", "ens_name": "agent.eth",
               "address": "0x1111...", "resolved_address": "0x1111...",
               "chain_id": 1, "reason": "The ENS name resolves to the claimed address."}
}
```

The identity signal is **advisory and separate**: it does not change the
performance score, the ranking weights, or the tier. An agent with no
ENS claim reports `identity.status: "not_provided"`; a claim made while
ENS is unconfigured reports `"unresolved"` (fail-closed), and the
registry used standalone, without the plugin's injected verifier,
reports `"not_checked"`. Verification runs when a summary is produced,
so each ranked agent with an ENS claim costs one chain-id check plus
one resolution against the configured endpoint.

## Safety model

- **Read-only.** No transactions are built, signed, or sent; no private
  key is read or needed. The only network traffic is ENS registry reads
  against the single configured endpoint.
- **Fail-closed.** Unconfigured, wrong-chain, unknown, malformed, and
  erroring lookups all degrade to `unresolved`; a mismatched claim is
  reported as `mismatch`, never silently dropped. No exception from a
  lookup can escape into ranking.
- **Conservative name handling.** Claims are lowercased and must match a
  strict ASCII ENS name shape; anything unusual is treated as malformed
  rather than normalized into a different name.
