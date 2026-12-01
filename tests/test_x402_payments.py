"""Tests for the optional x402 payment module.

Everything runs against a mocked HTTP opener and a stub signer: no
network access, no real signing, and no real key material. The dummy
key below is a well-known throwaway test value (32 bytes of 0x11) with
no funds anywhere.
"""
import base64
import importlib.util
import json
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location("daccord_x402_payments", ROOT / "x402_payments.py")
x402 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x402)

DUMMY_KEY = "0x" + "11" * 32
PAYER = "0x1111111111111111111111111111111111111111"
PAY_TO = "0x2222222222222222222222222222222222222222"
USDC_BASE_SEPOLIA = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
STUB_SIGNATURE = "0x" + "ab" * 65
NOW = 1_700_000_000


class FakeAccount:
    def __init__(self, address=PAYER):
        self.address = address


class FakeOpener:
    """Queued (status, body) responses; records every call."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, method, body, headers):
        self.calls.append({"url": url, "method": method, "body": body, "headers": headers})
        return self.responses.pop(0)


class FakeUSDC:
    def __init__(self, balance):
        self._balance = balance
        self.functions = self

    def balanceOf(self, address):
        assert address == PAYER
        balance = self._balance
        return types.SimpleNamespace(call=lambda: balance)


class FakeEth:
    def __init__(self, balance):
        self._usdc = FakeUSDC(balance)
        self.contract_address = None

    def contract(self, address=None, abi=None):
        self.contract_address = address
        return self._usdc


class FakeW3:
    def __init__(self, balance=0):
        self.eth = FakeEth(balance)


def make_config(**overrides):
    env = {
        "DACCORD_ETH_PRIVATE_KEY": DUMMY_KEY,
        "DACCORD_X402_ENABLED": "true",
        "DACCORD_X402_MAX_AMOUNT_USDC": "0.10",
    }
    env.update(overrides)
    return x402.load_config(env)


def payment_required_body(amount="50000", network="base-sepolia", scheme="exact"):
    return json.dumps({
        "x402Version": 1,
        "accepts": [{
            "scheme": scheme,
            "network": network,
            "maxAmountRequired": amount,
            "resource": "https://api.example.test/premium",
            "description": "Premium data",
            "mimeType": "application/json",
            "payTo": PAY_TO,
            "maxTimeoutSeconds": 300,
            "asset": USDC_BASE_SEPOLIA,
            "extra": {"name": "USD Coin", "version": "2"},
        }],
    }).encode("utf-8")


@pytest.fixture
def stub_signer(monkeypatch):
    captured = {}

    def fake_sign(account, **kwargs):
        captured.update(kwargs)
        captured["from"] = account.address
        return STUB_SIGNATURE

    monkeypatch.setattr(x402, "_load_account", lambda key: FakeAccount())
    monkeypatch.setattr(x402, "_sign_authorization", fake_sign)
    return captured


def test_config_defaults_and_cap_parsing():
    config = x402.load_config({})
    assert config["network"] == "base-sepolia"
    assert config["chain_id"] == 84532
    assert config["usdc_address"] == USDC_BASE_SEPOLIA
    assert config["rpc_url"] == "https://sepolia.base.org"
    assert config["payments_enabled"] is False
    assert config["max_amount_atomic"] is None
    assert config["private_key"] is None
    # Only the exact string "true" enables payments.
    assert x402.load_config({"DACCORD_X402_ENABLED": "True"})["payments_enabled"] is False
    assert x402.load_config({"DACCORD_X402_ENABLED": "1"})["payments_enabled"] is False
    # Cap parsing: human decimal string -> atomic USDC (6 decimals).
    assert x402.load_config({"DACCORD_X402_MAX_AMOUNT_USDC": "0.10"})["max_amount_atomic"] == 100000
    assert x402.load_config({"DACCORD_X402_MAX_AMOUNT_USDC": "1.5"})["max_amount_atomic"] == 1500000
    # Unparseable, non-positive, or over-precise caps are treated as unset.
    assert x402.load_config({"DACCORD_X402_MAX_AMOUNT_USDC": "lots"})["max_amount_atomic"] is None
    assert x402.load_config({"DACCORD_X402_MAX_AMOUNT_USDC": "0"})["max_amount_atomic"] is None
    assert x402.load_config({"DACCORD_X402_MAX_AMOUNT_USDC": "0.0000001"})["max_amount_atomic"] is None
    # Mainnet is reachable only by explicitly naming it.
    mainnet = x402.load_config({"DACCORD_X402_NETWORK": "base"})
    assert mainnet["chain_id"] == 8453
    assert mainnet["usdc_address"] == USDC_BASE


def test_status_reports_configuration_and_balance(monkeypatch):
    monkeypatch.setattr(x402, "_load_account", lambda key: FakeAccount())
    w3 = FakeW3(balance=250000)
    status = x402.get_status(make_config(), w3)
    assert status["configured"] is True
    assert status["address"] == PAYER
    assert status["network"] == "base-sepolia"
    assert status["chain_id"] == 84532
    assert status["usdc_address"] == USDC_BASE_SEPOLIA
    assert status["payments_enabled"] is True
    assert status["max_amount_usdc"] == "0.1"
    assert status["usdc_balance_atomic"] == 250000
    assert status["usdc_balance_usdc"] == "0.25"
    assert w3.eth.contract_address == USDC_BASE_SEPOLIA
    assert DUMMY_KEY not in json.dumps(status)


def test_status_without_key_reports_unconfigured():
    status = x402.get_status(x402.load_config({}), FakeW3())
    assert status["configured"] is False
    assert status["address"] is None
    assert status["usdc_balance_atomic"] is None
    assert status["payments_enabled"] is False


def test_fetch_non_402_passthrough(stub_signer):
    opener = FakeOpener((200, b'{"ok": true}'))
    result = x402.fetch_resource(make_config(), "https://api.example.test/free", opener=opener)
    assert result["status"] == 200
    assert result["paid"] is False
    assert result["body"] == '{"ok": true}'
    assert len(opener.calls) == 1
    assert "X-PAYMENT" not in opener.calls[0]["headers"]


def test_fetch_refused_when_disabled(stub_signer):
    opener = FakeOpener((402, payment_required_body()))
    config = make_config(DACCORD_X402_ENABLED="false")
    with pytest.raises(x402.X402Refused, match="disabled"):
        x402.fetch_resource(config, "https://api.example.test/premium", opener=opener)
    assert len(opener.calls) == 1  # no paid retry was attempted


def test_fetch_refused_without_key(stub_signer):
    opener = FakeOpener((402, payment_required_body()))
    config = make_config(DACCORD_ETH_PRIVATE_KEY="")
    with pytest.raises(x402.X402Refused, match="No payer key"):
        x402.fetch_resource(config, "https://api.example.test/premium", opener=opener)
    assert len(opener.calls) == 1


def test_fetch_refused_cap_unset_unparseable_and_over_cap(stub_signer):
    url = "https://api.example.test/premium"
    with pytest.raises(x402.X402Refused, match="No per-payment cap"):
        x402.fetch_resource(make_config(DACCORD_X402_MAX_AMOUNT_USDC=""),
                            url, opener=FakeOpener((402, payment_required_body())))
    with pytest.raises(x402.X402Refused, match="No per-payment cap"):
        x402.fetch_resource(make_config(DACCORD_X402_MAX_AMOUNT_USDC="lots"),
                            url, opener=FakeOpener((402, payment_required_body())))
    with pytest.raises(x402.X402Refused, match="exceeds the configured per-payment cap"):
        x402.fetch_resource(make_config(),
                            url, opener=FakeOpener((402, payment_required_body(amount="200000"))))


def test_fetch_refused_on_network_mismatch(stub_signer):
    opener = FakeOpener((402, payment_required_body(network="base")))
    with pytest.raises(x402.X402Refused, match="Network mismatch"):
        x402.fetch_resource(make_config(), "https://api.example.test/premium", opener=opener)
    assert len(opener.calls) == 1


def test_fetch_refused_without_exact_scheme(stub_signer):
    opener = FakeOpener((402, payment_required_body(scheme="upto")))
    with pytest.raises(x402.X402Refused, match="no 'exact' scheme"):
        x402.fetch_resource(make_config(), "https://api.example.test/premium", opener=opener)


def test_fetch_402_happy_path_signs_and_retries(stub_signer):
    opener = FakeOpener(
        (402, payment_required_body()),
        (200, b'{"data": "premium"}'),
    )
    result = x402.fetch_resource(
        make_config(), "https://api.example.test/premium",
        method="POST", json_body={"q": 1}, opener=opener, now=NOW,
    )
    assert result["status"] == 200
    assert result["paid"] is True
    assert result["payment"] == {
        "amount_usdc": "0.05",
        "amount_atomic": 50000,
        "pay_to": PAY_TO,
        "network": "base-sepolia",
        "asset": USDC_BASE_SEPOLIA,
    }
    assert result["body"] == '{"data": "premium"}'
    # The result never carries the signature or the key.
    rendered = json.dumps(result)
    assert "signature" not in rendered
    assert STUB_SIGNATURE not in rendered
    assert DUMMY_KEY not in rendered
    # Both calls carried the same JSON body; only the retry is paid.
    assert len(opener.calls) == 2
    for call in opener.calls:
        assert call["method"] == "POST"
        assert json.loads(call["body"].decode("utf-8")) == {"q": 1}
    assert "X-PAYMENT" not in opener.calls[0]["headers"]
    # The signer saw the requirement's EIP-712 domain and amount.
    assert stub_signer["chain_id"] == 84532
    assert stub_signer["asset"] == USDC_BASE_SEPOLIA
    assert stub_signer["pay_to"] == PAY_TO
    assert stub_signer["value"] == 50000
    assert stub_signer["domain_name"] == "USD Coin"
    assert stub_signer["domain_version"] == "2"
    assert stub_signer["valid_before"] - stub_signer["valid_after"] == 360
    # Decode the X-PAYMENT header and verify the payload structure.
    payload = json.loads(base64.b64decode(opener.calls[1]["headers"]["X-PAYMENT"]))
    assert payload["x402Version"] == 1
    assert payload["scheme"] == "exact"
    assert payload["network"] == "base-sepolia"
    authorization = payload["payload"]["authorization"]
    assert payload["payload"]["signature"] == STUB_SIGNATURE
    assert authorization["from"] == PAYER
    assert authorization["to"] == PAY_TO
    assert authorization["value"] == "50000"
    assert authorization["validAfter"] == str(NOW - 60)
    assert authorization["validBefore"] == str(NOW + 300)
    assert authorization["nonce"].startswith("0x")
    assert len(authorization["nonce"]) == 66


def test_fetch_signing_unavailable_without_eth_account(monkeypatch):
    monkeypatch.setitem(sys.modules, "eth_account", None)
    opener = FakeOpener((402, payment_required_body()))
    with pytest.raises(x402.X402Unavailable, match="eth_account"):
        x402.fetch_resource(make_config(), "https://api.example.test/premium", opener=opener)
    assert len(opener.calls) == 1


def test_invalid_key_error_never_leaks_key(monkeypatch):
    fake_eth_account = types.ModuleType("eth_account")

    class BadAccount:
        @staticmethod
        def from_key(key):
            # Deliberately include the key in the underlying error to prove
            # the module never lets it leak into its own messages.
            raise ValueError(f"invalid key material: {key}")

    fake_eth_account.Account = BadAccount
    monkeypatch.setitem(sys.modules, "eth_account", fake_eth_account)
    config = make_config(DACCORD_ETH_PRIVATE_KEY="0xdeadbeef")
    with pytest.raises(x402.X402Error) as excinfo:
        x402.get_status(config, FakeW3())
    assert "0xdeadbeef" not in str(excinfo.value)
    opener = FakeOpener((402, payment_required_body()))
    with pytest.raises(x402.X402Error) as excinfo:
        x402.fetch_resource(config, "https://api.example.test/premium", opener=opener)
    assert "0xdeadbeef" not in str(excinfo.value)


def test_plugin_registers_x402_tools(ctx):
    assert "daccord_x402_status" in ctx.tools
    assert "daccord_x402_fetch" in ctx.tools
    status = json.loads(ctx.tools["daccord_x402_status"]({}))
    assert status["network"] == "base-sepolia"
    assert status["payments_enabled"] is False
    assert status["configured"] is False
    refused = json.loads(ctx.tools["daccord_x402_fetch"]({}))
    assert refused["paid"] is False
    assert "error" in refused
