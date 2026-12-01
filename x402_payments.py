"""Optional x402 payment client for D/Accord — defensive, opt-in, env-configured.

This module gives a Hermes agent two tools, ``daccord_x402_status`` and
``daccord_x402_fetch``, so the agent can pay for HTTP resources that
answer ``402 Payment Required`` under the x402 protocol
(https://www.x402.org): the server replies with a JSON list of accepted
payments, the client signs an EIP-3009 ``TransferWithAuthorization`` for
USDC, and retries the request once with the payment in an ``X-PAYMENT``
header. It follows the same defensive pattern as the rest of D/Accord:
paying is off by default and must be explicitly enabled by the operator.

Safety model:

- The payer key is the same operator key the Ethereum wallet module
  uses, read only from the ``DACCORD_ETH_PRIVATE_KEY`` environment
  variable at call time. It is never written to disk by this plugin,
  never logged, and never included in return values or error messages.
  The signed payment payload is likewise never returned.
- Paying is refused unless ``DACCORD_X402_ENABLED`` is exactly
  ``"true"``, a key is configured, and a per-payment cap is set with
  ``DACCORD_X402_MAX_AMOUNT_USDC`` (a human decimal string such as
  ``"0.10"``). A 402 whose required amount exceeds the cap, or whose
  payment network differs from the configured one, is refused before
  anything is signed.
- The default network is Base Sepolia testnet. Base mainnet is used
  only when the operator explicitly sets ``DACCORD_X402_NETWORK=base``.
- ``eth_account`` (which ships with ``web3``) is an optional
  dependency. It is imported lazily, only when a payment is actually
  signed or an address derived; without it the plugin loads normally
  and the x402 tools report themselves unavailable for signing.
- This module is a client only: it holds no funds beyond the configured
  key, runs no facilitator, and never broadcasts anything itself — the
  resource server settles the signed authorization on-chain.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

DEFAULT_NETWORK = "base-sepolia"
_NETWORKS = {
    "base-sepolia": {
        "chain_id": 84532,
        "usdc": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
        "default_rpc_url": "https://sepolia.base.org",
    },
    "base": {
        "chain_id": 8453,
        "usdc": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "default_rpc_url": "https://mainnet.base.org",
    },
}
_USDC_DECIMALS = 6
_BODY_EXCERPT_CHARS = 2000
_MAX_RESPONSE_BYTES = 65536
_DEFAULT_TIMEOUT_SECONDS = 300

# Minimal ERC-20 fragment, enough to read a USDC balance.
_BALANCE_OF_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "_owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "balance", "type": "uint256"}],
        "type": "function",
    }
]


class X402Error(Exception):
    """Base class for safe, user-facing x402 tool errors."""


class X402Unavailable(X402Error):
    """The optional eth_account dependency is missing or unusable."""


class X402Refused(X402Error):
    """The requested payment was refused by the local safety configuration."""


def _parse_cap(raw: str) -> int | None:
    """Parse a human USDC cap string (e.g. "0.10") into atomic units.

    Returns None when the value is unset, unparseable, non-positive, or
    carries more precision than USDC's 6 decimals allow; a None cap
    refuses every payment.
    """
    if not raw:
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    atomic = amount * (10 ** _USDC_DECIMALS)
    if atomic != atomic.to_integral_value():
        return None
    return int(atomic)


def _atomic_to_usdc(atomic: int) -> str:
    whole, frac = divmod(int(atomic), 10 ** _USDC_DECIMALS)
    if frac == 0:
        return str(whole)
    return f"{whole}.{frac:06d}".rstrip("0")


def load_config(env: Mapping[str, str] | None = None) -> dict:
    """Read the x402 configuration from the environment, at call time."""
    source = os.environ if env is None else env
    network = (source.get("DACCORD_X402_NETWORK") or "").strip() or DEFAULT_NETWORK
    known = _NETWORKS.get(network)
    # The payer key is shared with the Ethereum wallet module by design:
    # one operator key, one place to configure it.
    private_key = (source.get("DACCORD_ETH_PRIVATE_KEY") or "").strip() or None
    max_amount_atomic = _parse_cap((source.get("DACCORD_X402_MAX_AMOUNT_USDC") or "").strip())
    rpc_url = (source.get("DACCORD_X402_RPC_URL") or "").strip()
    if not rpc_url:
        rpc_url = known["default_rpc_url"] if known else _NETWORKS[DEFAULT_NETWORK]["default_rpc_url"]
    return {
        "network": network,
        "network_known": known is not None,
        "chain_id": known["chain_id"] if known else None,
        "usdc_address": known["usdc"] if known else None,
        "rpc_url": rpc_url,
        "private_key": private_key,
        "payments_enabled": (source.get("DACCORD_X402_ENABLED") or "").strip() == "true",
        "max_amount_atomic": max_amount_atomic,
        "max_amount_usdc": _atomic_to_usdc(max_amount_atomic) if max_amount_atomic is not None else None,
    }


def create_provider(config: dict):
    """Build a web3 provider for the configured RPC endpoint (no network I/O yet)."""
    try:
        from web3 import Web3
    except ImportError:
        raise X402Unavailable(
            "x402 balance reporting unavailable: the optional 'web3' package "
            "is not installed. Install web3 to enable USDC balance reporting; "
            "all other D/Accord tools work without it."
        ) from None
    return Web3(Web3.HTTPProvider(config["rpc_url"], request_kwargs={"timeout": 20}))


def _load_account(private_key: str):
    """Derive the local account via eth_account; errors carry no key material."""
    try:
        from eth_account import Account
    except ImportError:
        raise X402Unavailable(
            "x402 signing unavailable: the optional 'eth_account' package "
            "(installed with web3) is not available. Install web3 to enable "
            "x402 payments; all other D/Accord tools work without it."
        ) from None
    try:
        return Account.from_key(private_key)
    except Exception:
        raise X402Error(
            "The configured DACCORD_ETH_PRIVATE_KEY is not a valid private key."
        ) from None


def get_status(config: dict, w3: Any = None) -> dict:
    """Report the x402 payer configuration and, when reachable, USDC balance."""
    status = {
        "network": config["network"],
        "chain_id": config["chain_id"],
        "usdc_address": config["usdc_address"],
        "rpc_url": config["rpc_url"],
        "payments_enabled": bool(config["payments_enabled"]),
        "max_amount_usdc": config["max_amount_usdc"],
        "max_amount_atomic": config["max_amount_atomic"],
        "configured": config["private_key"] is not None,
        "address": None,
        "usdc_balance_atomic": None,
        "usdc_balance_usdc": None,
    }
    if not config["network_known"]:
        status["message"] = (
            f"Unknown x402 network {config['network']!r}. Set "
            "DACCORD_X402_NETWORK to 'base-sepolia' or 'base'."
        )
        return status
    if config["private_key"] is None:
        status["message"] = (
            "No payer key configured. Set DACCORD_ETH_PRIVATE_KEY (the same "
            "key the Ethereum wallet tools use) to enable x402 payments."
        )
        return status
    try:
        account = _load_account(config["private_key"])
    except X402Unavailable as exc:
        status["message"] = str(exc)
        return status
    status["address"] = account.address
    if w3 is not None:
        try:
            usdc = w3.eth.contract(address=config["usdc_address"], abi=_BALANCE_OF_ABI)
            balance = int(usdc.functions.balanceOf(account.address).call())
            status["usdc_balance_atomic"] = balance
            status["usdc_balance_usdc"] = _atomic_to_usdc(balance)
        except Exception:
            status["message"] = (
                "USDC balance could not be read from the configured RPC "
                "endpoint; the payer configuration above is unaffected."
            )
    return status


def _http_request(url: str, method: str, body: bytes | None, headers: dict) -> tuple[int, bytes]:
    """Perform one HTTP request with urllib; HTTP error statuses are returned, not raised."""
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return int(response.status), response.read(_MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(_MAX_RESPONSE_BYTES)


def _excerpt(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    if len(text) > _BODY_EXCERPT_CHARS:
        return text[:_BODY_EXCERPT_CHARS] + "…[truncated]"
    return text


def _select_requirement(config: dict, payload: Any) -> dict:
    """Pick the 'exact' payment requirement for the configured network."""
    accepts = payload.get("accepts") if isinstance(payload, dict) else None
    if not isinstance(accepts, list) or not accepts:
        raise X402Error(
            "The 402 response did not include a parseable x402 'accepts' array."
        )
    exact = [e for e in accepts if isinstance(e, dict) and e.get("scheme") == "exact"]
    if not exact:
        raise X402Refused(
            "The 402 response offers no 'exact' scheme payment option; "
            "D/Accord x402 pays only with the exact scheme."
        )
    for entry in exact:
        if entry.get("network") == config["network"]:
            return entry
    offered = sorted({str(e.get("network")) for e in exact})
    raise X402Refused(
        f"Network mismatch: the 402 response requires payment on "
        f"{', '.join(offered)}, but D/Accord x402 is configured for "
        f"{config['network']}. Refusing to pay on a different network."
    )


def _requirement_amount(requirement: dict) -> int:
    raw = requirement.get("amount", requirement.get("maxAmountRequired"))
    if isinstance(raw, bool):
        raise X402Error("The 402 payment requirement has an invalid amount.")
    if isinstance(raw, int):
        amount = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        amount = int(raw.strip())
    else:
        raise X402Error("The 402 payment requirement has an invalid amount.")
    if amount <= 0:
        raise X402Error("The 402 payment requirement has an invalid amount.")
    return amount


def _sign_authorization(
    account: Any,
    *,
    domain_name: str,
    domain_version: str,
    chain_id: int,
    asset: str,
    pay_to: str,
    value: int,
    valid_after: int,
    valid_before: int,
    nonce: bytes,
) -> str:
    """Sign an EIP-3009 TransferWithAuthorization via EIP-712. Returns the hex signature."""
    try:
        from eth_account.messages import encode_typed_data
    except ImportError:
        raise X402Unavailable(
            "x402 signing unavailable: the optional 'eth_account' package "
            "(installed with web3) is not available. Install web3 to enable "
            "x402 payments; all other D/Accord tools work without it."
        ) from None
    typed_data = {
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "TransferWithAuthorization": [
                {"name": "from", "type": "address"},
                {"name": "to", "type": "address"},
                {"name": "value", "type": "uint256"},
                {"name": "validAfter", "type": "uint256"},
                {"name": "validBefore", "type": "uint256"},
                {"name": "nonce", "type": "bytes32"},
            ],
        },
        "primaryType": "TransferWithAuthorization",
        "domain": {
            "name": domain_name,
            "version": domain_version,
            "chainId": chain_id,
            "verifyingContract": asset,
        },
        "message": {
            "from": account.address,
            "to": pay_to,
            "value": value,
            "validAfter": valid_after,
            "validBefore": valid_before,
            "nonce": nonce,
        },
    }
    try:
        signed = account.sign_message(encode_typed_data(full_message=typed_data))
    except Exception:
        raise X402Error("Signing the x402 payment authorization failed locally.") from None
    signature = signed.signature.hex()
    return signature if signature.startswith("0x") else "0x" + signature


def fetch_resource(
    config: dict,
    url: Any,
    method: Any = "GET",
    json_body: Any = None,
    *,
    opener=None,
    now: int | None = None,
) -> dict:
    """Fetch a URL, paying an x402 'exact' requirement if the server answers 402.

    All payment refusals are decided locally, before anything is signed:
    payments must be enabled, a per-payment cap must be configured and
    cover the required amount, and the requirement's network must match
    the configured network. The private key is used only to sign locally
    and is never returned, logged, or embedded in an error; neither is
    the signed payment payload.
    """
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise X402Refused("url must be an http(s) URL.")
    method_name = str(method or "GET").strip().upper()
    if method_name not in ("GET", "POST"):
        raise X402Refused("method must be GET or POST.")
    body_bytes = None
    headers = {"Accept": "application/json"}
    if method_name == "POST":
        if json_body is None:
            raise X402Refused("json_body is required for POST requests.")
        try:
            body_bytes = json.dumps(json_body).encode("utf-8")
        except (TypeError, ValueError):
            raise X402Refused("json_body must be a JSON-serializable object.") from None
        headers["Content-Type"] = "application/json"
    do_request = opener if opener is not None else _http_request

    status, raw = do_request(url, method_name, body_bytes, dict(headers))
    if status != 402:
        return {"status": status, "paid": False, "body": _excerpt(raw)}

    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        raise X402Error(
            "The 402 response body was not valid JSON; no payment was made."
        ) from None
    requirement = _select_requirement(config, payload)

    if not config["payments_enabled"]:
        raise X402Refused(
            "x402 payments are disabled. Set DACCORD_X402_ENABLED=true to enable them."
        )
    if not config["network_known"]:
        raise X402Refused(
            f"Unknown x402 network {config['network']!r}. Set "
            "DACCORD_X402_NETWORK to 'base-sepolia' or 'base'."
        )
    if config["private_key"] is None:
        raise X402Refused(
            "No payer key configured. Set DACCORD_ETH_PRIVATE_KEY to pay."
        )
    cap = config["max_amount_atomic"]
    if cap is None:
        raise X402Refused(
            "No per-payment cap configured. Set DACCORD_X402_MAX_AMOUNT_USDC "
            "(for example \"0.10\") before paying."
        )
    amount = _requirement_amount(requirement)
    if amount > cap:
        raise X402Refused(
            f"Required payment of {_atomic_to_usdc(amount)} USDC exceeds the "
            f"configured per-payment cap of {config['max_amount_usdc']} USDC."
        )
    pay_to = requirement.get("payTo")
    if not isinstance(pay_to, str) or not pay_to.startswith("0x") or len(pay_to) != 42:
        raise X402Error("The 402 payment requirement has an invalid payTo address.")
    asset = requirement.get("asset") or config["usdc_address"]
    extra = requirement.get("extra") if isinstance(requirement.get("extra"), dict) else {}
    domain_name = str(extra.get("name") or "USD Coin")
    domain_version = str(extra.get("version") or "2")

    account = _load_account(config["private_key"])
    moment = int(time.time()) if now is None else int(now)
    timeout = requirement.get("maxTimeoutSeconds")
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        timeout = _DEFAULT_TIMEOUT_SECONDS
    nonce = secrets.token_bytes(32)
    signature = _sign_authorization(
        account,
        domain_name=domain_name,
        domain_version=domain_version,
        chain_id=int(config["chain_id"]),
        asset=asset,
        pay_to=pay_to,
        value=amount,
        valid_after=moment - 60,
        valid_before=moment + timeout,
        nonce=nonce,
    )
    payment_payload = {
        "x402Version": 1,
        "scheme": "exact",
        "network": config["network"],
        "payload": {
            "signature": signature,
            "authorization": {
                "from": account.address,
                "to": pay_to,
                "value": str(amount),
                "validAfter": str(moment - 60),
                "validBefore": str(moment + timeout),
                "nonce": "0x" + nonce.hex(),
            },
        },
    }
    encoded = base64.b64encode(
        json.dumps(payment_payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    retry_headers = dict(headers)
    retry_headers["X-PAYMENT"] = encoded
    final_status, final_raw = do_request(url, method_name, body_bytes, retry_headers)
    return {
        "status": final_status,
        "paid": True,
        "payment": {
            "amount_usdc": _atomic_to_usdc(amount),
            "amount_atomic": amount,
            "pay_to": pay_to,
            "network": config["network"],
            "asset": asset,
        },
        "body": _excerpt(final_raw),
    }
