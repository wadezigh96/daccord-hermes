"""Tests for the ENSv2 resolution path (Sepolia) in ens_identity.py.

Everything runs against a fully scripted fake provider: the fake plays
the ENSv2 Universal Resolver at the eth_call level, including the
EIP-3668 OffchainLookup -> gateway -> resolveWithProof round-trip with
a stubbed gateway. No network access, no real names, no key material.
"""
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ens = _load("daccord_ens_identity_v2", "ens_identity.py")

ADDRESS = "0x1111111111111111111111111111111111111111"
OTHER = "0x2222222222222222222222222222222222222222"
NAME = "agent.eth"
RESOLVER = "0x3333333333333333333333333333333333333333"
UR = ens.SEPOLIA_UNIVERSAL_RESOLVER_V2
SEPOLIA = 11155111

_RESOLVE_SEL = ens._RESOLVE_SELECTOR
_ADDR_SEL = ens._ADDR_SELECTOR
_NAME_SEL = ens._NAME_SELECTOR


# --- tiny ABI helpers (tests stay dependency-free, like the v1 tests) --------

def word(number):
    return number.to_bytes(32, "big")


def enc_blob(blob):
    return word(len(blob)) + blob + b"\x00" * ((-len(blob)) % 32)


def enc_pair(first, second):
    first_enc = enc_blob(first)
    return word(64) + word(64 + len(first_enc)) + first_enc + enc_blob(second)


def dec_pair(raw):
    first_off = int.from_bytes(raw[0:32], "big")
    second_off = int.from_bytes(raw[32:64], "big")

    def read(offset):
        length = int.from_bytes(raw[offset:offset + 32], "big")
        return raw[offset + 32:offset + 32 + length]

    return read(first_off), read(second_off)


def dns(name):
    out = bytearray()
    for label in name.split("."):
        out.append(len(label))
        out.extend(label.encode())
    out.append(0)
    return bytes(out)


def enc_resolve_result(response, resolver=RESOLVER):
    """ABI return value of UniversalResolver.resolve: (bytes, address)."""
    return word(64) + bytes(12) + bytes.fromhex(resolver[2:]) + enc_blob(response)


def enc_addr_response(address):
    return bytes(12) + bytes.fromhex(address[2:])


def enc_string_response(text):
    return word(32) + enc_blob(text.encode())


def unknown_name_error(dns_name):
    """The ENSv2 Universal Resolver's name-not-found revert (selector 0x77209fe8)."""
    return bytes.fromhex("77209fe8") + word(32) + enc_blob(dns_name)


def enc_string_array(strings):
    encs = [enc_blob(s.encode()) for s in strings]
    offsets = []
    position = 32 * len(encs)
    for enc in encs:
        offsets.append(word(position))
        position += len(enc)
    return word(len(encs)) + b"".join(offsets) + b"".join(encs)


def offchain_lookup_error(sender, urls, call_data, callback, extra_data):
    urls_tail = enc_string_array(urls)
    call_tail = enc_blob(call_data)
    extra_tail = enc_blob(extra_data)
    head = (
        bytes(12) + bytes.fromhex(sender[2:])
        + word(160)
        + word(160 + len(urls_tail))
        + callback + b"\x00" * 28
        + word(160 + len(urls_tail) + len(call_tail))
    )
    return ens._OFFCHAIN_LOOKUP_SELECTOR + head + urls_tail + call_tail + extra_tail


# --- fake provider -------------------------------------------------------------

class FakeRevert(Exception):
    """Stands in for web3's ContractCustomError: carries revert data."""

    def __init__(self, data):
        super().__init__("execution reverted")
        self.data = "0x" + data.hex()


class FakeEth:
    def __init__(self, handler, chain_id=SEPOLIA):
        self.chain_id = chain_id
        self._handler = handler
        self.calls = []

    def call(self, tx, ccip_read_enabled=True):
        assert ccip_read_enabled is False, 'web3 automatic CCIP-read must stay off'
        self.calls.append(tx)
        return self._handler(tx["to"], tx["data"])


class FakeW3:
    def __init__(self, handler, chain_id=SEPOLIA):
        self.eth = FakeEth(handler, chain_id)

    @staticmethod
    def is_address(value):
        return (
            isinstance(value, str)
            and value.startswith("0x")
            and len(value) == 42
            and all(c in "0123456789abcdefABCDEF" for c in value[2:])
        )

    @staticmethod
    def to_checksum_address(value):
        return value


def make_ur_handler(forward=None, primary=None):
    """A fake Universal Resolver serving direct (non-CCIP) answers.

    forward: {dns-encoded name: address} for addr() calls.
    primary: {dns-encoded reverse name: name string} for name() calls.
    Anything else reverts exactly like the real resolver does for an
    unknown name.
    """
    forward = forward or {}
    primary = primary or {}

    def handle(to, data):
        assert to == UR, f"unexpected call target {to}"
        assert data[:4] == _RESOLVE_SEL, "unexpected selector"
        dns_name, inner = dec_pair(data[4:])
        if inner[:4] == _ADDR_SEL and dns_name in forward:
            return enc_resolve_result(enc_addr_response(forward[dns_name]))
        if inner[:4] == _NAME_SEL and dns_name in primary:
            return enc_resolve_result(enc_string_response(primary[dns_name]))
        raise FakeRevert(unknown_name_error(dns_name))

    return handle


def sepolia_w3(forward=None, primary=None, **kwargs):
    return FakeW3(make_ur_handler(forward, primary), **kwargs)


# --- primitives -----------------------------------------------------------------


def test_keccak256_matches_published_vectors():
    assert ens._keccak256(b"").hex() == (
        "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    )
    assert ens._namehash("eth").hex() == (
        "93cdeb708b7545dc668eb9280176169d1c33cfd8ed6f04690a0bcc88a93fc4ae"
    )
    # The pinned selector constants really are the Keccak prefixes.
    assert ens._keccak256(b"resolve(bytes,bytes)")[:4] == ens._RESOLVE_SELECTOR
    assert ens._keccak256(b"addr(bytes32)")[:4] == ens._ADDR_SELECTOR
    assert ens._keccak256(b"name(bytes32)")[:4] == ens._NAME_SELECTOR
    assert ens._keccak256(
        b"OffchainLookup(address,string[],bytes,bytes4,bytes)"
    )[:4] == ens._OFFCHAIN_LOOKUP_SELECTOR


# --- chain-gate routing -----------------------------------------------------------


def test_sepolia_routes_to_v2_not_v1():
    # This fake has no w3.ens at all: a successful resolution can only
    # have come through the ENSv2 Universal Resolver path.
    w3 = sepolia_w3(forward={dns(NAME): ADDRESS})
    assert not hasattr(w3, "ens")
    assert ens.resolve_name(w3, NAME) == ADDRESS


def test_unsupported_chain_never_resolves():
    w3 = FakeW3(make_ur_handler({dns(NAME): ADDRESS}), chain_id=17000)
    assert ens.resolve_name(w3, NAME) is None
    assert w3.eth.calls == []  # the gate fires before any call is made


def test_sepolia_unknown_name_and_zero_address_fail_closed():
    w3 = sepolia_w3(forward={})
    assert ens.resolve_name(w3, NAME) is None
    zero = sepolia_w3(forward={dns(NAME): "0x0000000000000000000000000000000000000000"})
    assert ens.resolve_name(zero, NAME) is None


# --- verify_identity on Sepolia ---------------------------------------------------


def test_verify_verified_and_mismatch_on_sepolia():
    w3 = sepolia_w3(forward={dns(NAME): ADDRESS})
    result = ens.verify_identity(w3, NAME, ADDRESS)
    assert result["status"] == "verified"
    assert result["chain_id"] == SEPOLIA
    assert result["resolved_address"] == ADDRESS

    w3 = sepolia_w3(forward={dns(NAME): OTHER})
    result = ens.verify_identity(w3, NAME, ADDRESS)
    assert result["status"] == "mismatch"
    assert result["resolved_address"] == OTHER


def test_verify_single_sided_name_on_sepolia():
    w3 = sepolia_w3(forward={dns(NAME): ADDRESS})
    result = ens.verify_identity(w3, NAME, None)
    assert result["status"] == "resolved"
    assert "Sepolia (ENSv2)" in result["reason"]


# --- reverse resolution on Sepolia -------------------------------------------------

REVERSE_NAME = ADDRESS[2:] + ".addr.reverse"


def test_reverse_resolve_on_sepolia():
    w3 = sepolia_w3(
        forward={dns(NAME): ADDRESS},
        primary={dns(REVERSE_NAME): NAME},
    )
    assert ens.reverse_resolve(w3, ADDRESS) == NAME
    by_address = ens.verify_identity(w3, None, ADDRESS)
    assert by_address["status"] == "resolved"
    assert by_address["ens_name"] == NAME


def test_reverse_resolve_on_sepolia_requires_forward_confirmation():
    # The reverse record claims NAME, but NAME forward-resolves elsewhere.
    w3 = sepolia_w3(
        forward={dns(NAME): OTHER},
        primary={dns(REVERSE_NAME): NAME},
    )
    assert ens.reverse_resolve(w3, ADDRESS) is None


# --- CCIP-read (EIP-3668) -----------------------------------------------------------

GATEWAY_URL = "https://gateway.example/{sender}/{data}.json"
GATEWAY_CALL_DATA = bytes.fromhex("deadbeefcafe")
GATEWAY_EXTRA = bytes.fromhex("0123456789")
GATEWAY_RESPONSE = bytes.fromhex("aabbccdd")
CALLBACK_SEL = bytes.fromhex("f4d4d2f8")  # resolveWithProof(bytes,bytes)


def make_ccip_handler(proof_response, callback_reverts=False):
    def handle(to, data):
        if data[:4] == _RESOLVE_SEL:
            raise FakeRevert(offchain_lookup_error(
                UR, [GATEWAY_URL], GATEWAY_CALL_DATA, CALLBACK_SEL, GATEWAY_EXTRA,
            ))
        if data[:4] == CALLBACK_SEL:
            if callback_reverts:
                raise FakeRevert(bytes.fromhex("08c379a0"))  # opaque revert
            return enc_resolve_result(proof_response)
        raise AssertionError(f"unexpected call {data[:4].hex()}")

    return handle


def test_ccip_read_round_trip(monkeypatch):
    seen = {}

    def fake_fetch(url, sender, call_data, timeout=None):
        seen["url"] = url
        seen["sender"] = sender
        seen["call_data"] = call_data
        return GATEWAY_RESPONSE

    monkeypatch.setattr(ens, "_ccip_gateway_fetch", fake_fetch)
    w3 = FakeW3(make_ccip_handler(enc_addr_response(ADDRESS)))
    assert ens.resolve_name(w3, NAME) == ADDRESS
    # The gateway helper was handed the lookup's URL template, sender,
    # and call data, per EIP-3668.
    assert seen["url"] == GATEWAY_URL
    assert seen["sender"] == UR
    assert seen["call_data"] == GATEWAY_CALL_DATA
    # And the proof callback carried the gateway response + extra data.
    callback_tx = w3.eth.calls[-1]
    assert callback_tx["to"] == UR
    response, extra = dec_pair(callback_tx["data"][4:])
    assert response == GATEWAY_RESPONSE
    assert extra == GATEWAY_EXTRA


class FakeHTTPResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self, _limit=-1):
        return self._payload

    def geturl(self):
        return "https://gateway.example/lookup"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_ccip_gateway_fetch_get_substitution(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        return FakeHTTPResponse(json.dumps({"data": "0xaabbccdd"}).encode())

    monkeypatch.setattr(ens.urllib.request, "build_opener",
                        lambda *h: type("O", (), {"open": staticmethod(fake_urlopen)})())
    out = ens._ccip_gateway_fetch(GATEWAY_URL, UR, GATEWAY_CALL_DATA)
    assert out == GATEWAY_RESPONSE
    assert captured["url"] == (
        f"https://gateway.example/{UR}/0x{GATEWAY_CALL_DATA.hex()}.json"
    )


def test_ccip_gateway_fetch_post_form_and_bad_responses(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured["body"] = request.data
        return FakeHTTPResponse(json.dumps({"data": "0x00ff"}).encode())

    monkeypatch.setattr(ens.urllib.request, "build_opener",
                        lambda *h: type("O", (), {"open": staticmethod(fake_urlopen)})())
    out = ens._ccip_gateway_fetch("https://gateway.example/lookup", UR, GATEWAY_CALL_DATA)
    assert out == bytes.fromhex("00ff")
    assert json.loads(captured["body"]) == {
        "sender": UR, "data": "0x" + GATEWAY_CALL_DATA.hex(),
    }

    def garbage_urlopen(request, timeout=None):
        return FakeHTTPResponse(b"this is not json")

    monkeypatch.setattr(ens.urllib.request, "build_opener",
                        lambda *h: type("O", (), {"open": staticmethod(garbage_urlopen)})())
    assert ens._ccip_gateway_fetch(GATEWAY_URL, UR, GATEWAY_CALL_DATA) is None


def test_ccip_gateway_failure_fails_closed(monkeypatch):
    monkeypatch.setattr(ens, "_ccip_gateway_fetch", lambda *args: None)
    w3 = FakeW3(make_ccip_handler(enc_addr_response(ADDRESS)))
    assert ens.resolve_name(w3, NAME) is None
    result = ens.verify_identity(w3, NAME, ADDRESS)
    assert result["status"] == "unresolved"


def test_ccip_proof_revert_fails_closed(monkeypatch):
    monkeypatch.setattr(
        ens, "_ccip_gateway_fetch", lambda *args: GATEWAY_RESPONSE
    )
    w3 = FakeW3(make_ccip_handler(enc_addr_response(ADDRESS), callback_reverts=True))
    assert ens.resolve_name(w3, NAME) is None


def test_ccip_gateway_fetch_rejects_non_https():
    # The URL guard fires before any network access is attempted.
    assert ens._ccip_gateway_fetch(
        "http://insecure.example/{sender}/{data}", UR, b"\x00"
    ) is None


# --- security regressions (PR #18 review) -------------------------------------

def test_universal_resolver_is_stable_proxy_not_implementation():
    assert ens.SEPOLIA_UNIVERSAL_RESOLVER_V2.lower() == \
        "0xeeeeeeee14d718c2b47d9923deab1335e144eeee"


def test_malformed_address_response_fails_closed():
    # Extra trailing word: previously the last 20 bytes were trusted.
    def handle(to, data):
        return enc_resolve_result(enc_addr_response(ADDRESS) + enc_addr_response(OTHER))
    assert ens.resolve_name(FakeW3(handle), NAME) is None
    # Non-zero address padding.
    def handle2(to, data):
        return enc_resolve_result(b"\xff" * 12 + bytes.fromhex(ADDRESS[2:]))
    assert ens.resolve_name(FakeW3(handle2), NAME) is None


def test_ccip_sender_mismatch_fails_closed(monkeypatch):
    monkeypatch.setattr(ens, "_ccip_gateway_fetch",
                        lambda *a, **k: GATEWAY_RESPONSE)
    def handle(to, data):
        raise FakeRevert(offchain_lookup_error(
            OTHER, [GATEWAY_URL], GATEWAY_CALL_DATA, CALLBACK_SEL, GATEWAY_EXTRA))
    assert ens.resolve_name(FakeW3(handle), NAME) is None


def test_ccip_gateway_fetch_sender_only_template_posts(monkeypatch):
    captured = {}
    def fake_open(request, timeout=None):
        captured["url"] = request.full_url
        captured["body"] = request.data
        return FakeHTTPResponse(json.dumps({"data": "0x00ff"}).encode())
    monkeypatch.setattr(ens.urllib.request, "build_opener",
                        lambda *h: type("O", (), {"open": staticmethod(fake_open)})())
    out = ens._ccip_gateway_fetch(
        "https://gateway.example/{sender}", UR, GATEWAY_CALL_DATA)
    assert out == bytes.fromhex("00ff")
    assert captured["url"] == f"https://gateway.example/{UR}"
    assert json.loads(captured["body"])["data"] == "0x" + GATEWAY_CALL_DATA.hex()


def test_ccip_gateway_fetch_rejects_private_and_redirect_downgrade():
    assert ens._ccip_gateway_fetch(
        "https://127.0.0.1/{sender}/{data}", UR, b"\x00") is None
    assert ens._ccip_gateway_fetch(
        "https://10.0.0.5/{sender}/{data}", UR, b"\x00") is None
    assert ens._gateway_url_allowed("http://gateway.example/x") is False
    handler = ens._HttpsOnlyRedirectHandler()
    req = ens.urllib.request.Request("https://gateway.example/x")
    try:
        handler.redirect_request(req, None, 302, "Found", {},
                                 "http://gateway.example/x")
        raise AssertionError("downgrade redirect was allowed")
    except ens.urllib.error.HTTPError:
        pass
