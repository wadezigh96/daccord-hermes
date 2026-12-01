# Ethereum wallet tools (optional)

D/Accord ships two optional Ethereum tools so a Hermes agent can transact
on-chain under operator control:

- `daccord_eth_status` — read-only: configured wallet address, the actual
  chain reached, and its ETH balance.
- `daccord_eth_send` — send ETH from the configured wallet, in wei.

They are deliberately defensive, in the same style as the D/Accord guard:
off by default, gated in layers, and configured only through environment
variables.

## Requirements

- The `web3` Python package in the Hermes environment. It is an optional
  dependency, imported lazily only when one of these tools is called.
  Without it, the plugin loads normally, every other tool works, and the
  Ethereum tools report themselves unavailable.

```bash
pip install web3
```

## Configuration

All configuration is read from the environment at call time. Nothing is
stored on disk by the plugin.

| Variable | Meaning |
|---|---|
| `DACCORD_ETH_RPC_URL` | RPC endpoint. Defaults to a public Sepolia testnet endpoint (`https://ethereum-sepolia-rpc.publicnode.com`). |
| `DACCORD_ETH_PRIVATE_KEY` | Wallet private key. Required for balance reporting and sending. Never persisted, logged, or returned by the plugin. |
| `DACCORD_ETH_SEND_ENABLED` | Must be exactly `true` before any send is attempted. Any other value, including `True` or `1`, keeps sending disabled. |
| `DACCORD_ETH_MAX_SEND_WEI` | Per-transaction cap in wei. Sends are refused when this is unset, unparseable, or below the requested amount. |

Example (Sepolia testnet, cap of 0.01 ETH per transaction):

```bash
export DACCORD_ETH_PRIVATE_KEY="0x..."   # a testnet-only key you control
export DACCORD_ETH_SEND_ENABLED=true
export DACCORD_ETH_MAX_SEND_WEI=10000000000000000
# DACCORD_ETH_RPC_URL left unset: Sepolia default
```

## Safety model

- **Testnet first.** The default endpoint is Sepolia. The status tool
  always names the chain it actually reached (for example `Sepolia` or
  `Ethereum Mainnet`), so check `daccord_eth_status` before sending.
- **Triple gate on sends.** A send is refused — locally, before any
  transaction is built — unless the key is set, the enable flag is exactly
  `true`, and a cap is configured and covers the amount.
- **Key hygiene.** The key lives only in the process environment. Signing
  happens locally. Error messages are written so they can never contain
  the key, and tool results contain only the transaction hash, addresses,
  amount, and chain.
- **Small, dedicated wallet.** Use a fresh wallet funded only with what
  the agent is allowed to spend, and keep the cap low. Treat the cap as
  the maximum loss per transaction, not as a budget.
- **Mainnet is an operator decision.** Pointing `DACCORD_ETH_RPC_URL` at
  a mainnet endpoint makes sends real. D/Accord does not block this, but
  nothing about the defaults encourages it; validate on Sepolia first.
- **Plain ETH transfers only.** The send tool performs simple 21,000-gas
  ETH transfers. It does not call contracts, sign messages, or handle
  tokens.

## What the tools return

`daccord_eth_status` returns `configured`, `address`, `chain_id`,
`chain`, `balance_wei`, `balance_eth`, `send_enabled`, and
`max_send_wei`. Without a key it returns `configured: false` and a hint.

`daccord_eth_send` returns `sent: true` with `tx_hash`, `from`, `to`,
`value_wei`, and the chain fields, or `sent: false` with a plain-language
refusal reason (disabled, no key, no cap, over cap, invalid address, or
invalid amount).
