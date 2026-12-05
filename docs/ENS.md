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
(`ens_identity.py`) performs:

- **Forward resolution** — the ENS name is resolved to the address its
  owner has set.
- **Reverse resolution** — the address's primary ENS name is read back,
  and is only trusted when that name forward-resolves to the same
  address (anyone can point a name they control *at* an address in a
  reverse record claim; the forward check is what makes it evidence).

Resolution routes by the chain the configured endpoint is actually on:
Ethereum mainnet uses the classic ENS registry (ENSv1, through
web3.py's ENS support); Sepolia uses the ENSv2 Universal Resolver, as
described below. Both directions work on both chains.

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
| `DACCORD_ENS_RPC_URL` | RPC endpoint used for ENS lookups: Ethereum **mainnet** (ENSv1) or **Sepolia** (ENSv2). Unset means ENS verification is off — there is deliberately no default endpoint. |
| `DACCORD_ETH_RPC_URL` | Reused for ENS only when it is explicitly set and `DACCORD_ENS_RPC_URL` is not. The wallet module's Sepolia default is never inherited. |

```bash
export DACCORD_ENS_RPC_URL="https://your-mainnet-or-sepolia-rpc.example"
```

The `web3` Python package is required, as with the wallet tools; it is
an optional dependency imported lazily, and without it the plugin loads
normally and ENS simply reports unavailable.

## Chain gate and routing

Every lookup first asks the provider which chain it is actually on and
routes by the answer:

| Chain | Path |
|---|---|
| Ethereum mainnet (chain id 1) | Classic ENS registry (ENSv1) via web3.py's ENS support. |
| Sepolia (chain id 11155111) | ENSv2 Universal Resolver (ENSIP-10), with EIP-3668 CCIP-read for offchain resolvers. |
| Anything else | `unresolved`, with an explanation — never a false `verified`. |

## ENSv2 on Sepolia

Sepolia no longer resolves through the legacy ENS registry: the ENSv2
contracts are the live deployment there, and names registered through
the Sepolia ENS app (for example `daccord.eth`, registered 4 December
2026) exist only in ENSv2. The module therefore resolves Sepolia names
through the ENSv2 **Universal Resolver**:

- Address: `0xeEeEEEeE14D718C2B47D9923Deab1335E144EeEe` (the stable upgradable proxy, not the current implementation), taken from
  the official ENS deployments page
  (https://docs.ens.domains/learn/deployments/, read 4 December 2026)
  and verified with `eth_getCode` on Sepolia before being trusted.
  ENSv2 deployments are redeployed periodically; the address is a
  single named constant in `ens_identity.py`
  (`SEPOLIA_UNIVERSAL_RESOLVER_V2`), and if a redeploy ever makes it
  stale, lookups fail closed as `unresolved` rather than verifying
  against the wrong contracts.
- Forward resolution calls the resolver's ENSIP-10
  `resolve(bytes, bytes)` with a DNS-encoded name and an inner
  `addr(bytes32)` call. Reverse resolution uses the same entry point
  with the `<address>.addr.reverse` name and an inner `name(bytes32)`
  call, and the result is forward-confirmed exactly as on mainnet.
- **CCIP-read (EIP-3668).** When a name's resolver keeps its records
  offchain, the Universal Resolver reverts with `OffchainLookup`. The
  module parses that error, queries the named gateway (GET with
  `{sender}`/`{data}` substitution, or the POST form — HTTPS only,
  size-capped, time-limited). Each gateway hop, including redirects
  (at most three), is resolved once, every DNS answer must be a global
  address, and the connection is pinned to a validated IP while TLS
  SNI, certificate verification, and the Host header keep the original
  hostname, so DNS rebinding cannot steer a request to a private
  target between validation and connect. The module then proves the
  gateway's answer back
  on-chain through the callback the error specifies
  (`resolveWithProof`). At most four round-trips are followed; a
  gateway error, a malformed response, or a failed proof all degrade
  to `unresolved`.

Verified live on 4 December 2026 against Sepolia: `daccord.eth`
resolves through this path to its owner's address, `verify_identity`
reports `verified`, and the owner's address reverse-resolves to
`daccord.eth`.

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
  key is read or needed. Network traffic is ENS reads against the
  single configured endpoint, plus — only on the ENSv2 path, and only
  when a resolver demands it — read-only CCIP-read gateway requests to
  the HTTPS URLs that resolver itself names.
- **Fail-closed.** Unconfigured, wrong-chain, unknown, malformed, and
  erroring lookups all degrade to `unresolved`; gateway failures and
  unverifiable CCIP-read proofs degrade the same way. A mismatched
  claim is reported as `mismatch`, never silently dropped. No exception
  from a lookup can escape into ranking.
- **Conservative name handling.** Claims are lowercased and must match a
  strict ASCII ENS name shape; anything unusual is treated as malformed
  rather than normalized into a different name.
