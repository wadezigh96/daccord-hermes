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
  resolvers through the configured RPC endpoint (plus, on the ENSv2
  path, the read-only CCIP-read gateways a resolver itself names).
- **Chain-gated.** Every lookup first checks the provider's actual chain
  id and routes by it: Ethereum mainnet (chain id 1) resolves through
  the classic ENS registry (ENSv1, via web3.py's ENS support); Sepolia
  (chain id 11155111), where ENS now runs the ENSv2 contracts, resolves
  through the ENSv2 Universal Resolver with full EIP-3668 CCIP-read
  handling. Any other chain refuses to resolve, so a wrong-chain
  endpoint can never produce a misleading "verified".
- **Fail-closed.** Anything that cannot be positively confirmed —
  unconfigured, wrong chain, unknown name, gateway or provider error,
  malformed or unverifiable CCIP-read proof — is reported as
  ``unresolved`` (or ``mismatch`` when ENS positively resolves a name
  to a *different* address). An unresolved or mismatched identity is
  never treated as verified, and no exception escapes this module's
  public functions into the ranking flow.
- **Off by default.** No endpoint is configured unless the operator sets
  ``DACCORD_ENS_RPC_URL`` (or reuses an explicitly set
  ``DACCORD_ETH_RPC_URL``). Unlike the wallet module there is no default
  endpoint: silently querying a public RPC is an operator
  decision, not a default.
- ``web3`` is an optional dependency, imported lazily exactly as in
  ``eth_wallet.py``; without it the plugin loads normally and ENS
  identity simply reports itself unavailable.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.parse
from typing import Any, Mapping

MAINNET_CHAIN_ID = 1
SEPOLIA_CHAIN_ID = 11155111
_SUPPORTED_CHAIN_IDS = (MAINNET_CHAIN_ID, SEPOLIA_CHAIN_ID)
_CHAIN_NAMES = {
    1: "Ethereum Mainnet",
    5: "Goerli",
    17000: "Holesky",
    11155111: "Sepolia",
}
# ENSv2 Universal Resolver on Sepolia, taken from the official ENS
# deployments page (https://docs.ens.domains/learn/deployments/, read
# 4 December 2026) and verified live with eth_getCode on Sepolia before
# being trusted. ENSv2 deployments are redeployed periodically; if
# Sepolia resolution starts failing after a redeploy, update this
# constant from the same page — the chain gate and fail-closed design
# keep a stale address from ever producing a false "verified".
# Use the stable upgradable proxy, not the current implementation
# (0x24e1...42d72 at the time of writing): the proxy address is the
# canonical entry point and survives implementation upgrades.
SEPOLIA_UNIVERSAL_RESOLVER_V2 = "0xeeeeeeee14d718c2b47d9923deab1335e144eeee"
# Function and error selectors (Keccak-256 of the canonical signature,
# first four bytes). Pinned as constants and cross-checked against
# _keccak256 by the test suite.
_RESOLVE_SELECTOR = bytes.fromhex("9061b923")        # resolve(bytes,bytes)
_ADDR_SELECTOR = bytes.fromhex("3b3b57de")           # addr(bytes32)
_NAME_SELECTOR = bytes.fromhex("691f3431")           # name(bytes32)
_OFFCHAIN_LOOKUP_SELECTOR = bytes.fromhex("556f1830")  # OffchainLookup(address,string[],bytes,bytes4,bytes)
# EIP-3668: how many gateway round-trips a single resolution may take,
# and the largest gateway response this module will read.
_MAX_CCIP_ROUNDS = 4
_GATEWAY_TIMEOUT_SECONDS = 10
_GATEWAY_MAX_BYTES = 262144
_LOOKUP_TIMEOUT_SECONDS = 30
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
    """ENS is not configured, web3 is missing, or the chain is unsupported."""


def load_config(env: Mapping[str, str] | None = None) -> dict:
    """Read the ENS configuration from the environment, at call time.

    ``DACCORD_ENS_RPC_URL`` wins; an explicitly set ``DACCORD_ETH_RPC_URL``
    is reused when no ENS-specific endpoint is configured. The wallet
    module's Sepolia *default* is never inherited — an unset configuration
    means ENS is off; the operator chooses the network by choosing the
    endpoint (mainnet for ENSv1, Sepolia for ENSv2).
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
            "Ethereum mainnet or Sepolia RPC endpoint to enable ENS verification."
        )
    try:
        from web3 import Web3
    except ImportError:
        raise EnsUnavailable(
            "ENS identity unavailable: the optional 'web3' package is not "
            "installed. Install web3 to enable ENS verification; all other "
            "D/Accord tools work without it."
        ) from None
    provider = Web3.HTTPProvider(config["rpc_url"], request_kwargs={"timeout": 20})
    # Never let web3.py follow OffchainLookup URLs itself: that handler
    # would request contract-supplied URLs (including http/private
    # targets) outside this module's HTTPS-only gateway checks. The
    # Sepolia path handles EIP-3668 manually below; mainnet ENS calls
    # likewise must not trigger automatic CCIP-read requests.
    try:
        provider.global_ccip_read_enabled = False
    except Exception:
        pass
    return Web3(provider)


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


# --- Keccak-256 (stdlib-only) -------------------------------------------------
# ENS namehash and the function/error selectors above need Keccak-256 —
# the pre-NIST variant Ethereum uses, *not* hashlib.sha3_256. A compact
# pure-Python implementation is vendored here so the module stays
# stdlib-only at import time and fully testable without web3 installed.
# The test suite pins it against published Keccak-256 vectors.

_KECCAK_ROUND_CONSTANTS = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
    0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
    0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
    0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
    0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
    0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)
# Rotation offsets r[x][y] for the rho step.
_KECCAK_ROTATIONS = (
    (0, 36, 3, 41, 18),
    (1, 44, 10, 45, 2),
    (62, 6, 43, 15, 61),
    (28, 55, 25, 21, 56),
    (27, 20, 39, 8, 14),
)
_MASK64 = (1 << 64) - 1


def _rotl64(value: int, shift: int) -> int:
    if shift == 0:
        return value & _MASK64
    return ((value << shift) | (value >> (64 - shift))) & _MASK64


def _keccak_f1600(state: list) -> None:
    for rc in _KECCAK_ROUND_CONSTANTS:
        # theta
        columns = [
            state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20]
            for x in range(5)
        ]
        delta = [
            columns[(x + 4) % 5] ^ _rotl64(columns[(x + 1) % 5], 1)
            for x in range(5)
        ]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= delta[x]
        # rho and pi
        moved = [0] * 25
        for x in range(5):
            for y in range(5):
                moved[y + 5 * ((2 * x + 3 * y) % 5)] = _rotl64(
                    state[x + 5 * y], _KECCAK_ROTATIONS[x][y]
                )
        # chi
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = moved[x + 5 * y] ^ (
                    (~moved[(x + 1) % 5 + 5 * y]) & moved[(x + 2) % 5 + 5 * y]
                )
        # iota
        state[0] ^= rc


def _keccak256(data: bytes) -> bytes:
    """Keccak-256 digest of ``data`` (Ethereum's variant, suffix 0x01)."""
    rate = 136  # 1088-bit rate for a 256-bit digest
    padded = bytearray(data)
    gap = rate - (len(padded) % rate)
    if gap == 1:
        padded.append(0x81)
    else:
        padded.append(0x01)
        padded.extend(b"\x00" * (gap - 2))
        padded.append(0x80)
    state = [0] * 25
    for offset in range(0, len(padded), rate):
        block = padded[offset:offset + rate]
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(block[8 * i:8 * i + 8], "little")
        _keccak_f1600(state)
    out = bytearray()
    while len(out) < 32:
        for i in range(rate // 8):
            out.extend(state[i].to_bytes(8, "little"))
        if len(out) < 32:
            _keccak_f1600(state)
    return bytes(out[:32])


def _namehash(name: str) -> bytes:
    """The ENS namehash of a normalized name (EIP-137)."""
    node = b"\x00" * 32
    if name:
        for label in reversed(name.split(".")):
            node = _keccak256(node + _keccak256(label.encode("utf-8")))
    return node


def _dns_encode(name: str) -> bytes:
    """DNS wire-format encoding of a name, as ENSIP-10 resolve() expects."""
    out = bytearray()
    for label in name.split("."):
        encoded = label.encode("utf-8")
        out.append(len(encoded))
        out.extend(encoded)
    out.append(0)
    return bytes(out)


# --- Minimal ABI codec --------------------------------------------------------
# Only the shapes the ENSv2 path needs: dynamic bytes tuples, the
# (bytes, address) pair a Universal Resolver returns, an address word, a
# string, and the OffchainLookup error arguments. Hand-rolled so the
# module needs nothing beyond the standard library and web3's transport.

def _abi_encode_bytes_pair(first: bytes, second: bytes) -> bytes:
    def encode_blob(blob: bytes) -> bytes:
        padding = (-len(blob)) % 32
        return len(blob).to_bytes(32, "big") + blob + b"\x00" * padding

    first_enc = encode_blob(first)
    second_enc = encode_blob(second)
    return (
        (64).to_bytes(32, "big")
        + (64 + len(first_enc)).to_bytes(32, "big")
        + first_enc
        + second_enc
    )


def _abi_decode_resolve_result(raw: bytes) -> bytes | None:
    """Decode a Universal Resolver ``(bytes, address)`` return value.

    Strict canonical ABI only: exact offset, zero address padding,
    exact total length, zero tail padding. Anything else fails closed
    rather than being reinterpreted as a different result.
    """
    if len(raw) < 96:
        return None
    offset = int.from_bytes(raw[0:32], "big")
    if offset != 64 or raw[32:44] != b"\x00" * 12:
        return None
    length = int.from_bytes(raw[offset:offset + 32], "big")
    padded = ((length + 31) // 32) * 32
    if len(raw) != offset + 32 + padded:
        return None
    if raw[offset + 32 + length:] != b"\x00" * (padded - length):
        return None
    return raw[offset + 32:offset + 32 + length]


def _abi_decode_string(raw: bytes) -> str | None:
    """Decode an ABI-encoded string, strict canonical form only."""
    if len(raw) < 64:
        return None
    offset = int.from_bytes(raw[0:32], "big")
    if offset != 32:
        return None
    length = int.from_bytes(raw[offset:offset + 32], "big")
    padded = ((length + 31) // 32) * 32
    if len(raw) != offset + 32 + padded:
        return None
    if raw[offset + 32 + length:] != b"\x00" * (padded - length):
        return None
    try:
        return raw[offset + 32:offset + 32 + length].decode("utf-8")
    except UnicodeDecodeError:
        return None


def _abi_decode_offchain_lookup(data: bytes) -> dict | None:
    """Decode OffchainLookup(sender, urls, callData, callbackFunction, extraData)."""
    if len(data) < 4 + 5 * 32 or data[:4] != _OFFCHAIN_LOOKUP_SELECTOR:
        return None
    args = data[4:]
    try:
        sender = "0x" + args[12:32].hex()
        urls_offset = int.from_bytes(args[32:64], "big")
        call_data_offset = int.from_bytes(args[64:96], "big")
        callback = args[96:100]
        extra_data_offset = int.from_bytes(args[128:160], "big")

        def read_blob(offset: int) -> bytes | None:
            if offset + 32 > len(args):
                return None
            length = int.from_bytes(args[offset:offset + 32], "big")
            if offset + 32 + length > len(args):
                return None
            return args[offset + 32:offset + 32 + length]

        if urls_offset + 32 > len(args):
            return None
        url_count = int.from_bytes(args[urls_offset:urls_offset + 32], "big")
        if url_count > 16:
            return None
        urls = []
        for i in range(url_count):
            element_offset = int.from_bytes(
                args[urls_offset + 32 + 32 * i:urls_offset + 64 + 32 * i], "big"
            )
            blob = read_blob(urls_offset + 32 + element_offset)
            if blob is None:
                return None
            urls.append(blob.decode("utf-8"))
        call_data = read_blob(call_data_offset)
        extra_data = read_blob(extra_data_offset)
        if call_data is None or extra_data is None:
            return None
    except Exception:
        return None
    return {
        "sender": sender,
        "urls": urls,
        "call_data": call_data,
        "callback": callback,
        "extra_data": extra_data,
    }


# --- ENSv2 resolution on Sepolia (ENSIP-10 + EIP-3668 CCIP-read) -------------

def _checksum(w3: Any, address: str) -> str:
    """Checksum an address through the provider when possible."""
    try:
        return w3.to_checksum_address(address)
    except Exception:
        return address


def _extract_revert_data(exc: Exception) -> bytes | None:
    """Best-effort extraction of revert data from a provider exception.

    web3.py surfaces custom-error revert data on the exception's
    ``data`` attribute (hex string or bytes); other providers tuck it
    into the message or a dict argument. Anything unrecognized yields
    None, which callers treat as an opaque failure — fail-closed.
    """
    candidates = [getattr(exc, "data", None), getattr(exc, "message", None)]
    candidates.extend(exc.args or ())
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = candidate.get("data")
        if isinstance(candidate, (bytes, bytearray)) and candidate:
            return bytes(candidate)
        if isinstance(candidate, str) and candidate.startswith("0x") and len(candidate) > 10:
            try:
                return bytes.fromhex(candidate[2:])
            except ValueError:
                continue
    return None


def _eth_call(w3: Any, to: str, data: bytes) -> tuple[bytes | None, bytes | None]:
    """One read-only eth_call. Returns (result, None) or (None, revert data).

    Never raises: a transport failure returns (None, None), which the
    resolution loop treats exactly like an opaque revert.
    """
    try:
        result = w3.eth.call({"to": to, "data": data}, ccip_read_enabled=False)
    except Exception as exc:
        return None, _extract_revert_data(exc)
    if isinstance(result, str):  # some providers/fakes return hex strings
        try:
            result = bytes.fromhex(result[2:] if result.startswith("0x") else result)
        except ValueError:
            return None, None
    if not isinstance(result, (bytes, bytearray)):
        return None, None
    return bytes(result), None


def _gateway_url_allowed(url: str) -> bool:
    """HTTPS URL with a public host; no credentials, no private IPs."""
    try:
        parsed = urllib.parse.urlsplit(url)
        _ = parsed.port  # raises ValueError on an out-of-range port
    except Exception:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.port == 0:
        return False
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    return _is_public_ip(ip)


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for a genuinely global unicast address.

    ``is_global`` alone is not enough on every Python version: site-local
    fec0::/10 and NAT64/IPv4-compatible embeddings of private IPv4
    addresses can report global, so embedded forms are judged by the
    IPv4 they carry and special-purpose ranges are refused explicitly.
    """
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if ip.teredo is not None:
            embedded = ip.teredo[1]
        if embedded is None and int(ip) >> 32 == 0:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is None and ip in ipaddress.ip_network("64:ff9b::/96"):
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            return _is_public_ip(embedded)
        if ip.is_site_local:
            return False
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_reserved
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_unspecified
    )


def _public_gateway_addresses(host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Resolve a gateway host once and require every answer to be global.

    Returning the validated addresses (instead of letting an HTTP client
    resolve the hostname again at connect time) is what closes the DNS
    rebinding TOCTOU: the caller connects to one of these exact IPs.
    A mixed public/private answer is refused outright.
    """
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return [literal] if _is_public_ip(literal) else []
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for _family, _type, _proto, _canon, sockaddr in answers:
        ip = ipaddress.ip_address(sockaddr[0])
        if not _is_public_ip(ip):
            return []
        if ip not in addresses:
            addresses.append(ip)
    return addresses


def _pinned_https_once(url: str, method: str, body: bytes | None,
                       headers: dict[str, str], timeout: float) -> tuple[int, dict[str, str], bytes] | None:
    """One HTTPS request to a validated, pinned IP.

    TLS SNI and certificate hostname verification still use the original
    hostname, and the Host header carries it too, so pinning changes only
    which address is dialed, never which identity is authenticated.
    Returns (status, headers, payload) or None on any failure.
    """
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").rstrip(".")
    port = parsed.port or 443
    host_ascii = host.encode("idna").decode("ascii")
    addresses = _public_gateway_addresses(host_ascii, port)
    if not addresses:
        return None
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    host_header = f"[{host_ascii}]" if ":" in host_ascii else host_ascii
    if port != 443:
        host_header += f":{port}"
    request_headers = {
        **headers,
        "Host": host_header,
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    context = ssl.create_default_context()
    deadline = time.monotonic() + timeout
    for ip in addresses:
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            return None
        raw = None
        conn = None
        try:
            raw = socket.create_connection((str(ip), port), timeout=timeout)
            tls = context.wrap_socket(raw, server_hostname=host_ascii)
            raw = None  # owned by the TLS socket now
            conn = http.client.HTTPConnection(host_ascii, port, timeout=timeout)
            conn.sock = tls
            conn.request(method, target, body=body, headers=request_headers)
            response = conn.getresponse()
            payload = response.read(_GATEWAY_MAX_BYTES + 1)
            response_headers = {k.lower(): v for k, v in response.getheaders()}
            return response.status, response_headers, payload
        except Exception:
            pass  # try the next validated address
        finally:
            if conn is not None:
                conn.close()
            if raw is not None:
                raw.close()
    return None


def _ccip_gateway_fetch(url: str, sender: str, call_data: bytes,
                        timeout: float | None = None) -> bytes | None:
    """Ask one CCIP-read gateway for its signed response data (EIP-3668).

    Per EIP-3668, a URL template containing ``{data}`` is fetched with
    GET; otherwise (including ``{sender}``-only templates) the JSON
    form is POSTed to the sender-substituted URL. HTTPS only, including
    every redirect hop. Each hop's host is resolved once, every DNS
    answer must be a global address, and the connection is pinned to a
    validated IP, so a rebinding hostname cannot steer the request to a
    private target between validation and connect.
    """
    try:
        if "{data}" in url:
            target = url.replace("{sender}", sender).replace(
                "{data}", "0x" + call_data.hex()
            )
            method, body = "GET", None
            headers = {"Accept": "application/json"}
        else:
            target = url.replace("{sender}", sender)
            method = "POST"
            body = json.dumps(
                {"sender": sender, "data": "0x" + call_data.hex()}
            ).encode("utf-8")
            headers = {"Accept": "application/json",
                       "Content-Type": "application/json"}
        budget = _GATEWAY_TIMEOUT_SECONDS if timeout is None else timeout
        if budget <= 0:
            return None
        deadline = time.monotonic() + min(_GATEWAY_TIMEOUT_SECONDS, budget)
        for _hop in range(4):  # initial request + at most 3 redirects
            if not _gateway_url_allowed(target):
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            result = _pinned_https_once(target, method, body, headers, remaining)
            if result is None:
                return None
            status, response_headers, payload = result
            if status in (301, 302, 303, 307, 308):
                location = response_headers.get("location")
                if not location:
                    return None
                target = urllib.parse.urljoin(target, location)
                if status == 303 or (status in (301, 302) and method == "POST"):
                    method, body = "GET", None
                    headers = {"Accept": "application/json"}
                continue
            if not 200 <= status < 300:
                return None
            if len(payload) > _GATEWAY_MAX_BYTES:
                return None
            parsed = json.loads(payload.decode("utf-8"))
            data = parsed.get("data") if isinstance(parsed, dict) else None
            if not isinstance(data, str) or not data.startswith("0x"):
                return None
            return bytes.fromhex(data[2:])
        return None
    except Exception:
        return None

def _v2_resolve_raw(w3: Any, name: str, inner_call: bytes) -> bytes | None:
    """Resolve one inner resolver call through the ENSv2 Universal Resolver.

    Follows EIP-3668: when the resolver reverts with OffchainLookup, the
    named gateways are queried and the answer is proven back on-chain
    through the callback the error specifies (resolveWithProof). Any
    failure — unknown name, gateway error, malformed proof, too many
    round-trips — returns None. Never raises.
    """
    to = _checksum(w3, SEPOLIA_UNIVERSAL_RESOLVER_V2)
    data = _RESOLVE_SELECTOR + _abi_encode_bytes_pair(_dns_encode(name), inner_call)
    deadline = time.monotonic() + _LOOKUP_TIMEOUT_SECONDS
    for _round in range(_MAX_CCIP_ROUNDS + 1):
        if time.monotonic() >= deadline:
            return None
        result, revert = _eth_call(w3, to, data)
        if result is not None:
            return _abi_decode_resolve_result(result)
        if revert is None or not revert.startswith(_OFFCHAIN_LOOKUP_SELECTOR):
            return None
        lookup = _abi_decode_offchain_lookup(revert)
        if lookup is None:
            return None
        # The lookup must come from the contract we actually called;
        # otherwise a nested revert could redirect the proof callback
        # (and gateway traffic) to an unrelated contract.
        if lookup["sender"].lower() != to.lower():
            return None
        response = None
        for url in lookup["urls"]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            response = _ccip_gateway_fetch(
                url, lookup["sender"], lookup["call_data"], timeout=remaining
            )
            if response is not None:
                break
        if response is None:
            return None
        to = _checksum(w3, lookup["sender"])
        data = lookup["callback"] + _abi_encode_bytes_pair(
            response, lookup["extra_data"]
        )
    return None


def _v2_resolve_address(w3: Any, normalized: str) -> str | None:
    """Forward-resolve a name on Sepolia through ENSv2, or None."""
    inner = _ADDR_SELECTOR + _namehash(normalized)
    response = _v2_resolve_raw(w3, normalized, inner)
    if response is None or len(response) != 32 or response[:12] != b"\x00" * 12:
        return None
    candidate = "0x" + response[12:].hex()
    if int(candidate, 16) == 0:
        return None
    return normalize_address(w3, candidate)


def _v2_primary_name(w3: Any, checksum_address: str) -> str | None:
    """Read an address's primary name on Sepolia through ENSv2, or None.

    Uses the standard reverse record (``<hex>.addr.reverse`` with a
    ``name(bytes32)`` call) through the same Universal Resolver; the
    caller forward-confirms the result before trusting it.
    """
    reverse_name = checksum_address[2:].lower() + ".addr.reverse"
    inner = _NAME_SELECTOR + _namehash(reverse_name)
    response = _v2_resolve_raw(w3, reverse_name, inner)
    if response is None:
        return None
    return _abi_decode_string(response)


def _chain_id(w3: Any) -> int | None:
    try:
        return int(w3.eth.chain_id)
    except Exception:
        return None


def _chain_name(chain_id: int | None) -> str:
    if chain_id is None:
        return "unknown chain"
    return _CHAIN_NAMES.get(chain_id, f"chain {chain_id}")


def _network_label(chain_id: int | None) -> str:
    """Human label for the ENS deployment a supported chain resolves through."""
    if chain_id == SEPOLIA_CHAIN_ID:
        return "Sepolia (ENSv2)"
    return "Ethereum Mainnet"


def resolve_name(w3: Any, name: Any) -> str | None:
    """Resolve an ENS name to its address, or None.

    Routes by the provider's actual chain: mainnet resolves through the
    classic ENS registry (ENSv1), Sepolia through the ENSv2 Universal
    Resolver. Returns None — never raises — when the provider is
    missing, the chain is unsupported, the name is malformed or unknown,
    or the lookup fails for any reason.
    """
    normalized = normalize_name(name)
    if w3 is None or normalized is None:
        return None
    chain_id = _chain_id(w3)
    if chain_id == SEPOLIA_CHAIN_ID:
        try:
            return _v2_resolve_address(w3, normalized)
        except Exception:
            return None
    if chain_id != MAINNET_CHAIN_ID:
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
    the forward record is not identity evidence. Works on mainnet
    (ENSv1) and on Sepolia, where the primary name is read through the
    ENSv2 Universal Resolver and forward-confirmed the same way.
    """
    if w3 is None:
        return None
    chain_id = _chain_id(w3)
    if chain_id not in _SUPPORTED_CHAIN_IDS:
        return None
    checksum = normalize_address(w3, address)
    if checksum is None:
        return None
    try:
        if chain_id == SEPOLIA_CHAIN_ID:
            primary = _v2_primary_name(w3, checksum)
        else:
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
    if chain_id not in _SUPPORTED_CHAIN_IDS:
        result["reason"] = (
            f"ENS verification requires Ethereum Mainnet or Sepolia "
            f"(ENSv2); the configured endpoint reached {_chain_name(chain_id)}."
        )
        return result
    label = _network_label(chain_id)
    if result["ens_name"] is not None:
        resolved = resolve_name(w3, result["ens_name"])
        result["resolved_address"] = resolved
        if resolved is None:
            result["reason"] = f"The ENS name did not resolve on {label}."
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
        result["reason"] = f"The ENS name resolves on {label}."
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
            "mainnet or Sepolia RPC endpoint to enable ENS verification."
        )
        return status
    if w3 is None:
        status["message"] = "The web3 provider could not be built."
        return status
    chain_id = _chain_id(w3)
    status["chain_id"] = chain_id
    status["chain"] = _chain_name(chain_id)
    status["ens_available"] = chain_id in _SUPPORTED_CHAIN_IDS
    if status["ens_available"]:
        status["network"] = _network_label(chain_id)
    else:
        status["message"] = (
            f"ENS verification requires Ethereum Mainnet or Sepolia "
            f"(ENSv2); the configured endpoint reached {_chain_name(chain_id)}."
        )
    return status
