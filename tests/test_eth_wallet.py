"""Tests for the optional Ethereum wallet module.

Everything runs against a fully mocked provider: no network access and no
real key material. The dummy key below is a well-known throwaway test value
(32 bytes of 0x11) with no funds anywhere.
"""
import importlib.util
import json
import pathlib
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location("daccord_eth_wallet", ROOT / "eth_wallet.py")
eth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eth)

DUMMY_KEY = "0x" + "11" * 32
ADDRESS = "0x1111111111111111111111111111111111111111"
RECIPIENT = "0x2222222222222222222222222222222222222222"


class FakeAccount:
    def __init__(self, address=ADDRESS):
        self.address = address
        self.signed_tx = None

    def sign_transaction(self, tx):
        self.signed_tx = tx
        return SimpleNamespace(raw_transaction=b"\xde\xad\xbe\xef")


class FakeEth:
    def __init__(self, balance=0):
        self.chain_id = 11155111
        self._balance = balance
        self.account = self  # web3 exposes account under eth
        self.sent_raw = []
        self.account_obj = FakeAccount()

    def from_key(self, key):
        if key != DUMMY_KEY:
            # Deliberately include the key in the underlying error to prove
            # the module never lets it leak into its own messages.
            raise ValueError(f"invalid key material: {key}")
        return self.account_obj

    def get_balance(self, address):
        assert address == ADDRESS
        return self._balance

    def get_transaction_count(self, address):
        return 7

    @property
    def gas_price(self):
        return 10**9

    def send_raw_transaction(self, raw):
        self.sent_raw.append(raw)
        return SimpleNamespace(hex=lambda: "ab12cd")


class FakeW3:
    def __init__(self, balance=0):
        self.eth = FakeEth(balance)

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


def make_config(**overrides):
    env = {
        "DACCORD_ETH_PRIVATE_KEY": DUMMY_KEY,
        "DACCORD_ETH_SEND_ENABLED": "true",
        "DACCORD_ETH_MAX_SEND_WEI": "1000000",
    }
    env.update(overrides)
    return eth.load_config(env)


def test_config_defaults_and_gates():
    config = eth.load_config({})
    assert config["rpc_url"] == eth.DEFAULT_RPC_URL
    assert config["private_key"] is None
    assert config["send_enabled"] is False
    assert config["max_send_wei"] is None
    # Only the exact string "true" enables sending.
    assert eth.load_config({"DACCORD_ETH_SEND_ENABLED": "True"})["send_enabled"] is False
    assert eth.load_config({"DACCORD_ETH_SEND_ENABLED": "1"})["send_enabled"] is False
    assert eth.load_config({"DACCORD_ETH_SEND_ENABLED": "true"})["send_enabled"] is True
    # An unparseable cap is treated as unset, which refuses sends.
    assert eth.load_config({"DACCORD_ETH_MAX_SEND_WEI": "lots"})["max_send_wei"] is None


def test_status_with_mocked_balance():
    w3 = FakeW3(balance=2 * 10**18 + 10**17)
    status = eth.get_status(w3, make_config())
    assert status["configured"] is True
    assert status["address"] == ADDRESS
    assert status["chain_id"] == 11155111
    assert status["chain"] == "Sepolia"
    assert status["balance_wei"] == 2 * 10**18 + 10**17
    assert status["balance_eth"] == "2.1"
    assert status["send_enabled"] is True


def test_status_without_key_reports_unconfigured():
    status = eth.get_status(FakeW3(), eth.load_config({}))
    assert status["configured"] is False
    assert status["address"] is None
    assert status["balance_wei"] is None
    assert status["chain"] == "Sepolia"


def test_send_refused_when_disabled():
    w3 = FakeW3()
    config = make_config(DACCORD_ETH_SEND_ENABLED="false")
    with pytest.raises(eth.EthRefused, match="disabled"):
        eth.send_eth(w3, config, RECIPIENT, 1000)
    assert w3.eth.sent_raw == []


def test_send_refused_without_key():
    w3 = FakeW3()
    config = make_config(DACCORD_ETH_PRIVATE_KEY="")
    with pytest.raises(eth.EthRefused, match="No wallet key"):
        eth.send_eth(w3, config, RECIPIENT, 1000)
    assert w3.eth.sent_raw == []


def test_send_refused_over_cap_and_without_cap():
    w3 = FakeW3()
    with pytest.raises(eth.EthRefused, match="exceeds the configured per-transaction cap"):
        eth.send_eth(w3, make_config(), RECIPIENT, 1_000_001)
    with pytest.raises(eth.EthRefused, match="No per-transaction cap"):
        eth.send_eth(w3, make_config(DACCORD_ETH_MAX_SEND_WEI=""), RECIPIENT, 1000)
    assert w3.eth.sent_raw == []


def test_send_refused_for_invalid_address_and_amount():
    w3 = FakeW3()
    with pytest.raises(eth.EthRefused, match="not a valid Ethereum address"):
        eth.send_eth(w3, make_config(), "not-an-address", 1000)
    with pytest.raises(eth.EthRefused, match="positive integer"):
        eth.send_eth(w3, make_config(), RECIPIENT, 0)
    with pytest.raises(eth.EthRefused, match="positive integer"):
        eth.send_eth(w3, make_config(), RECIPIENT, True)
    assert w3.eth.sent_raw == []


def test_send_success_returns_tx_hash_and_signs_expected_tx():
    w3 = FakeW3()
    result = eth.send_eth(w3, make_config(), RECIPIENT, "1000")
    assert result["sent"] is True
    assert result["tx_hash"] == "0xab12cd"
    assert result["from"] == ADDRESS
    assert result["to"] == RECIPIENT
    assert result["value_wei"] == 1000
    assert result["chain"] == "Sepolia"
    signed = w3.eth.account_obj.signed_tx
    assert signed["value"] == 1000
    assert signed["chainId"] == 11155111
    assert signed["nonce"] == 7
    assert w3.eth.sent_raw == [b"\xde\xad\xbe\xef"]
    assert DUMMY_KEY not in json.dumps(result)


def test_invalid_key_error_never_leaks_key():
    w3 = FakeW3()
    config = make_config(DACCORD_ETH_PRIVATE_KEY="0xdeadbeef")
    with pytest.raises(eth.EthError) as excinfo:
        eth.get_status(w3, config)
    assert "0xdeadbeef" not in str(excinfo.value)
    with pytest.raises(eth.EthError) as excinfo:
        eth.send_eth(w3, config, RECIPIENT, 1000)
    assert "0xdeadbeef" not in str(excinfo.value)


def test_plugin_loads_without_web3_and_eth_tools_degrade(ctx, monkeypatch):
    # Simulate the optional dependency being absent, whatever the host has.
    monkeypatch.setitem(__import__("sys").modules, "web3", None)
    assert "daccord_eth_status" in ctx.tools
    assert "daccord_eth_send" in ctx.tools
    status = json.loads(ctx.tools["daccord_eth_status"]({}))
    assert status["available"] is False
    assert "web3" in status["error"]
    sent = json.loads(ctx.tools["daccord_eth_send"]({"to": RECIPIENT, "value_wei": "1"}))
    assert sent["sent"] is False
    # The rest of the plugin is unaffected.
    core = json.loads(ctx.tools["daccord_status"]({}))
    assert core["characters_active"] is True
