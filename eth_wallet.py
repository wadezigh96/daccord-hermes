"""Optional Ethereum wallet for D/Accord — defensive, opt-in, env-configured.

This module gives a Hermes agent two tools, ``daccord_eth_status`` and
``daccord_eth_send``, so the agent can hold and move small amounts of ETH
under operator control. It follows the same defensive pattern as the rest of
D/Accord: everything dangerous is off by default and must be explicitly
enabled by the operator.

Safety model:

- The private key is read only from the ``DACCORD_ETH_PRIVATE_KEY``
  environment variable at call time. It is never written to disk by this
  plugin, never logged, and never included in return values or error
  messages.
- Sending is refused unless ``DACCORD_ETH_SEND_ENABLED`` is exactly
  ``"true"``, a key is configured, and a per-transaction cap is set with
  ``DACCORD_ETH_MAX_SEND_WEI``. Amounts above the cap are refused before
  any transaction is built.
- The default RPC endpoint is a public Sepolia testnet endpoint, so the
  out-of-the-box behavior is testnet-only. Pointing
  ``DACCORD_ETH_RPC_URL`` at a mainnet endpoint is an explicit operator
  decision; the status tool always reports the actual chain it reaches.
- ``web3`` is an optional dependency. It is imported lazily, only when a
  tool is called; without it the plugin loads normally and the Ethereum
  tools report themselves unavailable.
"""
from __future__ import annotations

import os
from typing import Any, Mapping

DEFAULT_RPC_URL = "https://ethereum-sepolia-rpc.publicnode.com"
_CHAIN_NAMES = {
    1: "Ethereum Mainnet",
    5: "Goerli",
    17000: "Holesky",
    11155111: "Sepolia",
}


class EthError(Exception):
    """Base class for safe, user-facing Ethereum tool errors."""


class EthUnavailable(EthError):
    """The optional web3 dependency is missing or the provider cannot be built."""


class EthRefused(EthError):
    """The requested operation was refused by the local safety configuration."""


def load_config(env: Mapping[str, str] | None = None) -> dict:
    """Read the wallet configuration from the environment, at call time."""
    source = os.environ if env is None else env
    rpc_url = (source.get("DACCORD_ETH_RPC_URL") or "").strip() or DEFAULT_RPC_URL
    private_key = (source.get("DACCORD_ETH_PRIVATE_KEY") or "").strip() or None
    send_enabled = (source.get("DACCORD_ETH_SEND_ENABLED") or "").strip() == "true"
    raw_cap = (source.get("DACCORD_ETH_MAX_SEND_WEI") or "").strip()
    max_send_wei: int | None = None
    if raw_cap:
        try:
            parsed = int(raw_cap)
            max_send_wei = parsed if parsed > 0 else None
        except ValueError:
            max_send_wei = None
    return {
        "rpc_url": rpc_url,
        "private_key": private_key,
        "send_enabled": send_enabled,
        "max_send_wei": max_send_wei,
    }


def create_provider(config: dict):
    """Build a web3 provider for the configured RPC endpoint (no network I/O yet)."""
    try:
        from web3 import Web3
    except ImportError:
        raise EthUnavailable(
            "Ethereum tools unavailable: the optional 'web3' package is not "
            "installed. Install web3 to enable daccord_eth_status and "
            "daccord_eth_send; all other D/Accord tools work without it."
        ) from None
    return Web3(Web3.HTTPProvider(config["rpc_url"], request_kwargs={"timeout": 20}))


def _account(w3: Any, private_key: str):
    """Derive the local account; errors are re-raised without key material."""
    try:
        return w3.eth.account.from_key(private_key)
    except Exception:
        raise EthError(
            "The configured DACCORD_ETH_PRIVATE_KEY is not a valid private key."
        ) from None


def _chain_name(chain_id: int) -> str:
    return _CHAIN_NAMES.get(chain_id, f"chain {chain_id}")


def _wei_to_eth(wei: int) -> str:
    whole, frac = divmod(int(wei), 10**18)
    if frac == 0:
        return str(whole)
    return f"{whole}.{frac:018d}".rstrip("0")


def get_status(w3: Any, config: dict) -> dict:
    """Report the configured wallet's address, chain, and ETH balance."""
    chain_id = int(w3.eth.chain_id)
    status = {
        "chain_id": chain_id,
        "chain": _chain_name(chain_id),
        "send_enabled": bool(config["send_enabled"]),
        "max_send_wei": config["max_send_wei"],
        "configured": config["private_key"] is not None,
        "address": None,
        "balance_wei": None,
        "balance_eth": None,
    }
    if config["private_key"] is None:
        status["message"] = (
            "No wallet key configured. Set DACCORD_ETH_PRIVATE_KEY to enable "
            "balance reporting and (with the send gates) sending."
        )
        return status
    account = _account(w3, config["private_key"])
    balance = int(w3.eth.get_balance(account.address))
    status["address"] = account.address
    status["balance_wei"] = balance
    status["balance_eth"] = _wei_to_eth(balance)
    return status


def _normalize_value(value: Any) -> int:
    if isinstance(value, bool):
        raise EthRefused("value_wei must be a positive integer amount of wei.")
    if isinstance(value, int):
        amount = value
    elif isinstance(value, str) and value.strip().isdigit():
        amount = int(value.strip())
    else:
        raise EthRefused("value_wei must be a positive integer amount of wei.")
    if amount <= 0:
        raise EthRefused("value_wei must be a positive integer amount of wei.")
    return amount


def send_eth(w3: Any, config: dict, to: Any, value_wei: Any) -> dict:
    """Send ETH from the configured wallet, subject to the local safety gates.

    All refusals are decided locally, before any transaction is built or
    submitted. The private key is used only to sign locally and is never
    returned, logged, or embedded in an error.
    """
    if not config["send_enabled"]:
        raise EthRefused(
            "Sending is disabled. Set DACCORD_ETH_SEND_ENABLED=true to enable it."
        )
    if config["private_key"] is None:
        raise EthRefused(
            "No wallet key configured. Set DACCORD_ETH_PRIVATE_KEY to send."
        )
    amount = _normalize_value(value_wei)
    cap = config["max_send_wei"]
    if cap is None:
        raise EthRefused(
            "No per-transaction cap configured. Set DACCORD_ETH_MAX_SEND_WEI "
            "before sending."
        )
    if amount > cap:
        raise EthRefused(
            f"Amount {amount} wei exceeds the configured per-transaction cap "
            f"of {cap} wei."
        )
    if not isinstance(to, str) or not w3.is_address(to):
        raise EthRefused("Recipient is not a valid Ethereum address.")
    checksum_to = w3.to_checksum_address(to)
    account = _account(w3, config["private_key"])
    chain_id = int(w3.eth.chain_id)
    tx = {
        "from": account.address,
        "to": checksum_to,
        "value": amount,
        "nonce": int(w3.eth.get_transaction_count(account.address)),
        "gas": 21000,
        "gasPrice": int(w3.eth.gas_price),
        "chainId": chain_id,
    }
    try:
        signed = account.sign_transaction(tx)
    except Exception:
        raise EthError("Signing the transaction failed locally.") from None
    raw = getattr(signed, "raw_transaction", None)
    if raw is None:
        raw = signed.rawTransaction
    tx_hash = w3.eth.send_raw_transaction(raw)
    digest = tx_hash.hex() if hasattr(tx_hash, "hex") else str(tx_hash)
    if not digest.startswith("0x"):
        digest = "0x" + digest
    return {
        "sent": True,
        "tx_hash": digest,
        "from": account.address,
        "to": checksum_to,
        "value_wei": amount,
        "chain_id": chain_id,
        "chain": _chain_name(chain_id),
    }
