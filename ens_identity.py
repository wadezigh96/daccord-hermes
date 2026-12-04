"""Optional ENS identity verification for D/Accord — read-only, opt-in.

Registered Hermes and A2A agents may publish an ENS name (for example
``agent.eth``) and/or an Ethereum address as their identity. This module
checks such claims against the Ethereum Name Service so the agent ranking
can carry an identity-evidence signal next to the observed-performance
evidence it already reports:

- ``resolve_name`` turns an ENS name into the address it resolves to.
- ``reverse_resolve`` turns an address into its primary ENS name, and
  only trusts that name when it forward-resolves back to the address.
- ``verify_identity`` compares a claimed (ENS name, address) pair and
  reports ``verified``, ``mismatch``, ``resolved`` (only one side was
  claimed and it checks out), or ``unresolved``.

Safety model, in the same defensive style as the rest of D/Accord:

- **Read-only.** This module never builds, signs, or sends a transaction
  and never touches a private key. It only reads the ENS registry and
  resolvers through the configured RPC endpoint.
- **Mainnet-gated.** ENS's canonical registry lives on Ethereum mainnet
  (chain id 1). Every lookup first checks the provider's actual chain id
  and refuses to resolve on any other chain, so a testnet or wrong-chain
  endpoint can never produce a misleading "verified".
- **Fail-closed.** Anything that cannot be positively confirmed —
  unconfigured, wrong chain, unknown name, provider error — is reported
  as ``unresolved`` (or ``mismatch`` when ENS positively resolves a name
  to a *different* address). An unresolved or mismatched identity is
  never treated as verified, and no exception escapes this module's
  public functions into the ranking flow.
- **Off by default.** No endpoint is configured unless the operator sets
  ``DACCORD_ENS_RPC_URL`` (or reuses an explicitly set
  ``DACCORD_ETH_RPC_URL``). Unlike the wallet module there is no default
  endpoint: silently querying a public mainnet RPC is an operator
  decision, not a default.
- ``web3`` is an optional dependency, imported lazily exactly as in
  ``eth_wallet.py``; without it the plugin loads normally and ENS
  identity simply reports itself unavailable.
"""
from __future__ import annotations

import os
import re
from typing import Any, Mapping

MAINNET_CHAIN_ID = 1
_CHAIN_NAMES = {
    1: "Ethereum Mainnet",
    5: "Goerli",
    17000: "Holesky",
    11155111: "Sepolia",
}
# Deliberately ASCII-strict: identity claims are validated conservatively
# and anything unusual fails closed as unresolved rather than being
# normalized into a different name.
_NAME_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$"
)
_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


class EnsError(Exception):
    """Base class for safe, user-facing ENS identity errors."""


class EnsUnavailable(EnsError):
    """ENS is not configured, web3 is missing, or the chain is not mainnet."""


def load_config(env: Mapping[str, str] | None = None) -> dict:
    """Read the ENS configuration from the environment, at call time.

    ``DACCORD_ENS_RPC_URL`` wins; an explicitly set ``DACCORD_ETH_RPC_URL``
    is reused when no ENS-specific endpoint is configured. The wallet
    module's Sepolia *default* is never inherited — ENS needs mainnet, so
    an unset configuration means ENS is off, not testnet.
    """
    source = os.environ if env is None else env
    rpc_url = (source.get("DACCORD_ENS_RPC_URL") or "").strip()
    if not rpc_url:
        rpc_url = (source.get("DACCORD_ETH_RPC_URL") or "").strip()
    return {"rpc_url": rpc_url or None, "configured": bool(rpc_url)}


def create_provider(config: dict):
    """Build a web3 provider for the configured RPC endpoint (no network I/O yet)."""
    if not config.get("configured"):
        raise EnsUnavailable(
            "ENS identity is not configured: set DACCORD_ENS_RPC_URL to an "
            "Ethereum mainnet RPC endpoint to enable ENS verification."
        )
    try:
        from web3 import Web3
    except ImportError:
        raise EnsUnavailable(
            "ENS identity unavailable: the optional 'web3' package is not "
            "installed. Install web3 to enable ENS verification; all other "
            "D/Accord tools work without it."
        ) from None
    return Web3(Web3.HTTPProvider(config["rpc_url"], request_kwargs={"timeout": 20}))


def normalize_name(name: Any) -> str | None:
    """Normalize an ENS name claim, or return None when it is not well-formed."""
    if not isinstance(name, str):
        return None
    candidate = name.strip().lower()
    if len(candidate) > 255 or not _NAME_RE.fullmatch(candidate):
        return None
    return candidate


def normalize_address(w3: Any, value: Any) -> str | None:
    """Return the checksummed form of a valid address claim, else None."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not _ADDRESS_RE.fullmatch(candidate):
        return None
    if w3 is not None:
        try:
            if not w3.is_address(candidate):
                return None
            return w3.to_checksum_address(candidate)
        except Exception:
            return None
    return candidate


def _chain_id(w3: Any) -> int | None:
    try:
        return int(w3.eth.chain_id)
    except Exception:
        return None


def _on_mainnet(w3: Any) -> bool:
    return _chain_id(w3) == MAINNET_CHAIN_ID


def _chain_name(chain_id: int | None) -> str:
    if chain_id is None:
        return "unknown chain"
    return _CHAIN_NAMES.get(chain_id, f"chain {chain_id}")


def resolve_name(w3: Any, name: Any) -> str | None:
    """Resolve an ENS name to its address on mainnet, or None.

    Returns None — never raises — when the provider is missing, the
    provider is not on Ethereum mainnet, the name is malformed or
    unknown, or the lookup fails for any reason.
    """
    normalized = normalize_name(name)
    if w3 is None or normalized is None or not _on_mainnet(w3):
        return None
    try:
        resolved = w3.ens.address(normalized)
    except Exception:
        return None
    return normalize_address(w3, resolved)


def reverse_resolve(w3: Any, address: Any) -> str | None:
    """Return the primary ENS name for an address, or None.

    A primary name is only trusted when it forward-resolves back to the
    same address; a name anyone can point at an address without owning
    the forward record is not identity evidence.
    """
    if w3 is None or not _on_mainnet(w3):
        return None
    checksum = normalize_address(w3, address)
    if checksum is None:
        return None
    try:
        primary = w3.ens.name(checksum)
    except Exception:
        return None
    normalized = normalize_name(primary)
    if normalized is None:
        return None
    forward = resolve_name(w3, normalized)
    if forward is None or forward.lower() != checksum.lower():
        return None
    return normalized


def verify_identity(w3: Any, ens_name: Any = None, claimed_address: Any = None) -> dict:
    """Verify an agent's claimed ENS identity. Never raises.

    Statuses:

    - ``verified`` — the ENS name resolves to exactly the claimed address.
    - ``mismatch`` — the ENS name resolves to a different address.
    - ``resolved`` — only one side was claimed and it checks out (the name
      resolves to some address, or the address has a verified primary
      name). Informational; weaker than ``verified``.
    - ``unresolved`` — anything else: unconfigured, wrong chain, unknown
      name, malformed claim, or a provider error. Fail-closed.
    """
    result = {
        "status": "unresolved",
        "ens_name": normalize_name(ens_name),
        "address": None,
        "resolved_address": None,
        "chain_id": None,
        "reason": "",
    }
    if w3 is None:
        result["reason"] = "ENS provider unavailable."
        return result
    result["address"] = normalize_address(w3, claimed_address)
    if ens_name and result["ens_name"] is None:
        result["reason"] = "The claimed ENS name is not well-formed."
        return result
    if claimed_address and result["address"] is None:
        result["reason"] = "The claimed address is not a valid Ethereum address."
        return result
    if result["ens_name"] is None and result["address"] is None:
        result["reason"] = "No ENS name or address was claimed."
        return result
    chain_id = _chain_id(w3)
    result["chain_id"] = chain_id
    if chain_id != MAINNET_CHAIN_ID:
        result["reason"] = (
            f"ENS verification requires Ethereum Mainnet; the configured "
            f"endpoint reached {_chain_name(chain_id)}."
        )
        return result
    if result["ens_name"] is not None:
        resolved = resolve_name(w3, result["ens_name"])
        result["resolved_address"] = resolved
        if resolved is None:
            result["reason"] = "The ENS name did not resolve on Ethereum Mainnet."
            return result
        if result["address"] is not None:
            if resolved.lower() == result["address"].lower():
                result["status"] = "verified"
                result["reason"] = "The ENS name resolves to the claimed address."
            else:
                result["status"] = "mismatch"
                result["reason"] = "The ENS name resolves to a different address."
            return result
        result["status"] = "resolved"
        result["reason"] = "The ENS name resolves on Ethereum Mainnet."
        return result
    primary = reverse_resolve(w3, result["address"])
    if primary is not None:
        result["status"] = "resolved"
        result["ens_name"] = primary
        result["resolved_address"] = result["address"]
        result["reason"] = "The address has a verified primary ENS name."
    else:
        result["reason"] = "The address has no verified primary ENS name."
    return result


def get_status(w3: Any, config: dict) -> dict:
    """Report whether ENS identity verification is configured and reachable."""
    status = {
        "configured": bool(config.get("configured")),
        "chain_id": None,
        "chain": None,
        "ens_available": False,
    }
    if not config.get("configured"):
        status["message"] = (
            "ENS identity is off. Set DACCORD_ENS_RPC_URL to an Ethereum "
            "mainnet RPC endpoint to enable ENS verification."
        )
        return status
    if w3 is None:
        status["message"] = "The web3 provider could not be built."
        return status
    chain_id = _chain_id(w3)
    status["chain_id"] = chain_id
    status["chain"] = _chain_name(chain_id)
    status["ens_available"] = chain_id == MAINNET_CHAIN_ID
    if not status["ens_available"]:
        status["message"] = (
            f"ENS verification requires Ethereum Mainnet; the configured "
            f"endpoint reached {_chain_name(chain_id)}."
        )
    return status
