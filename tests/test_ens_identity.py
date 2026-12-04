"""Tests for the optional ENS identity module and its ranking wiring.

Everything runs against fully mocked providers/ENS resolvers: no network
access, no real names, and no key material. Addresses below are the same
well-known throwaway test values used in tests/test_eth_wallet.py.
"""
import importlib.util
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ens = _load("daccord_ens_identity", "ens_identity.py")
ranking = _load("daccord_agent_ranking_ens", "agent_ranking.py")

ADDRESS = "0x1111111111111111111111111111111111111111"
OTHER = "0x2222222222222222222222222222222222222222"
NAME = "agent.eth"


class FakeEns:
    """Minimal stand-in for web3's ENS interface (w3.ens)."""

    def __init__(self, records=None, primary=None, raises=False):
        self._records = records or {}          # name -> address
        self._primary = primary or {}          # address.lower() -> name
        self._raises = raises

    def address(self, name):
        if self._raises:
            raise RuntimeError("resolver exploded")
        return self._records.get(name)

    def name(self, address):
        if self._raises:
            raise RuntimeError("resolver exploded")
        return self._primary.get(str(address).lower())


class FakeEth:
    def __init__(self, chain_id=1):
        self.chain_id = chain_id


class FakeW3:
    def __init__(self, chain_id=1, records=None, primary=None, raises=False):
        self.eth = FakeEth(chain_id)
        self.ens = FakeEns(records, primary, raises)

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


def mainnet_w3(**kwargs):
    return FakeW3(chain_id=1, **kwargs)


# --- configuration -----------------------------------------------------------


def test_config_unconfigured_by_default():
    config = ens.load_config({})
    assert config["configured"] is False
    assert config["rpc_url"] is None


def test_config_ens_url_wins_and_eth_url_is_fallback():
    config = ens.load_config({"DACCORD_ENS_RPC_URL": "https://ens.example"})
    assert config == {"rpc_url": "https://ens.example", "configured": True}
    config = ens.load_config({
        "DACCORD_ENS_RPC_URL": "https://ens.example",
        "DACCORD_ETH_RPC_URL": "https://eth.example",
    })
    assert config["rpc_url"] == "https://ens.example"
    config = ens.load_config({"DACCORD_ETH_RPC_URL": "https://eth.example"})
    assert config["rpc_url"] == "https://eth.example"
    # Blank values count as unset.
    config = ens.load_config({"DACCORD_ENS_RPC_URL": "  ", "DACCORD_ETH_RPC_URL": ""})
    assert config["configured"] is False


def test_create_provider_requires_configuration():
    with pytest.raises(ens.EnsUnavailable, match="not configured"):
        ens.create_provider(ens.load_config({}))


def test_status_reports_unconfigured():
    status = ens.get_status(None, ens.load_config({}))
    assert status["configured"] is False
    assert status["ens_available"] is False


# --- forward resolution --------------------------------------------------------


def test_resolve_name_success():
    w3 = mainnet_w3(records={NAME: ADDRESS})
    assert ens.resolve_name(w3, NAME) == ADDRESS
    # Claims are normalized before lookup.
    assert ens.resolve_name(w3, "  Agent.ETH ") == ADDRESS


def test_resolve_name_unknown_returns_none():
    w3 = mainnet_w3(records={})
    assert ens.resolve_name(w3, NAME) is None


def test_resolve_name_blocked_on_unsupported_chain():
    w3 = FakeW3(chain_id=17000, records={NAME: ADDRESS})
    assert ens.resolve_name(w3, NAME) is None


def test_resolve_name_rejects_malformed_names():
    w3 = mainnet_w3(records={NAME: ADDRESS})
    for bad in ("", "agent", "agent..eth", "-agent.eth", "agent .eth", "a b.eth", None, 42):
        assert ens.resolve_name(w3, bad) is None


def test_resolve_name_swallows_resolver_errors():
    w3 = mainnet_w3(records={NAME: ADDRESS}, raises=True)
    assert ens.resolve_name(w3, NAME) is None
    assert ens.resolve_name(None, NAME) is None


# --- reverse resolution --------------------------------------------------------


def test_reverse_resolve_success():
    w3 = mainnet_w3(records={NAME: ADDRESS}, primary={ADDRESS.lower(): NAME})
    assert ens.reverse_resolve(w3, ADDRESS) == NAME


def test_reverse_resolve_requires_forward_confirmation():
    # A primary name that forward-resolves to someone else is not evidence.
    w3 = mainnet_w3(records={NAME: OTHER}, primary={ADDRESS.lower(): NAME})
    assert ens.reverse_resolve(w3, ADDRESS) is None
    # Neither is a primary name with no forward record at all.
    w3 = mainnet_w3(records={}, primary={ADDRESS.lower(): NAME})
    assert ens.reverse_resolve(w3, ADDRESS) is None


def test_reverse_resolve_unknown_and_off_mainnet():
    assert ens.reverse_resolve(mainnet_w3(), ADDRESS) is None
    w3 = FakeW3(chain_id=17000, records={NAME: ADDRESS},
                primary={ADDRESS.lower(): NAME})
    assert ens.reverse_resolve(w3, ADDRESS) is None
    assert ens.reverse_resolve(mainnet_w3(), "not-an-address") is None


# --- verify_identity -----------------------------------------------------------


def test_verify_verified_match_is_case_insensitive():
    stored = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    claimed = "0xAaAaAaAaAaAaAaAaAaAaAaAaAaAaAaAaAaAaAaAa"
    w3 = mainnet_w3(records={NAME: stored})
    result = ens.verify_identity(w3, NAME, claimed)
    assert result["status"] == "verified"
    assert result["resolved_address"] == stored
    assert result["chain_id"] == 1


def test_verify_mismatch():
    w3 = mainnet_w3(records={NAME: OTHER})
    result = ens.verify_identity(w3, NAME, ADDRESS)
    assert result["status"] == "mismatch"
    assert result["resolved_address"] == OTHER


def test_verify_unresolved_for_unknown_name():
    result = ens.verify_identity(mainnet_w3(), NAME, ADDRESS)
    assert result["status"] == "unresolved"
    assert result["resolved_address"] is None


def test_verify_unresolved_on_unsupported_chain_and_without_provider():
    w3 = FakeW3(chain_id=17000, records={NAME: ADDRESS})
    result = ens.verify_identity(w3, NAME, ADDRESS)
    assert result["status"] == "unresolved"
    assert "Mainnet" in result["reason"]
    assert ens.verify_identity(None, NAME, ADDRESS)["status"] == "unresolved"


def test_verify_unresolved_on_sepolia_when_v2_lookup_fails():
    # Sepolia is a supported chain (ENSv2), but this fake provider has no
    # working Universal Resolver transport, so the claim fails closed.
    w3 = FakeW3(chain_id=11155111, records={NAME: ADDRESS})
    result = ens.verify_identity(w3, NAME, ADDRESS)
    assert result["status"] == "unresolved"
    assert result["chain_id"] == 11155111
    assert "Sepolia (ENSv2)" in result["reason"]


def test_verify_unresolved_for_malformed_claims_and_errors():
    w3 = mainnet_w3(records={NAME: ADDRESS})
    assert ens.verify_identity(w3, "not a name", ADDRESS)["status"] == "unresolved"
    assert ens.verify_identity(w3, NAME, "0x123")["status"] == "unresolved"
    assert ens.verify_identity(w3, None, None)["status"] == "unresolved"
    exploding = mainnet_w3(records={NAME: ADDRESS}, raises=True)
    assert ens.verify_identity(exploding, NAME, ADDRESS)["status"] == "unresolved"


def test_verify_single_sided_claims_resolve():
    w3 = mainnet_w3(records={NAME: ADDRESS}, primary={ADDRESS.lower(): NAME})
    by_name = ens.verify_identity(w3, NAME, None)
    assert by_name["status"] == "resolved"
    assert by_name["resolved_address"] == ADDRESS
    by_address = ens.verify_identity(w3, None, ADDRESS)
    assert by_address["status"] == "resolved"
    assert by_address["ens_name"] == NAME
    assert ens.verify_identity(mainnet_w3(), None, ADDRESS)["status"] == "unresolved"


# --- registry wiring -----------------------------------------------------------


def _register_a2a(registry, **overrides):
    args = {
        "agent_id": "agent-a", "name": "Researcher", "kind": "a2a",
        "capabilities": ["research"], "source": "https://example.org/agent-card.json",
        "endpoint": "https://example.org",
    }
    args.update(overrides)
    return registry.register(**args)


def test_registry_identity_verified_via_injected_verifier(tmp_path):
    seen = {}

    def verifier(ens_name, eth_address):
        seen["call"] = (ens_name, eth_address)
        return {"status": "verified", "ens_name": ens_name, "address": eth_address}

    registry = ranking.AgentRegistry(tmp_path, identity_verifier=verifier)
    item = _register_a2a(registry, ens_name="Agent.ETH", eth_address=ADDRESS)
    assert item["ens_name"] == "agent.eth"  # normalized at registration
    assert item["eth_address"] == ADDRESS
    assert item["identity"]["status"] == "verified"
    assert seen["call"] == ("agent.eth", ADDRESS)


def test_registry_identity_states_without_verifier(tmp_path):
    registry = ranking.AgentRegistry(tmp_path)
    claimed = _register_a2a(registry, ens_name=NAME, eth_address=ADDRESS)
    assert claimed["identity"]["status"] == "not_checked"
    unclaimed = _register_a2a(registry, agent_id="agent-b")
    assert unclaimed["identity"]["status"] == "not_provided"
    assert unclaimed["ens_name"] == "" and unclaimed["eth_address"] == ""


def test_registry_verifier_failure_fails_closed_and_score_is_untouched(tmp_path):
    def broken(ens_name, eth_address):
        raise RuntimeError("rpc down")

    registry = ranking.AgentRegistry(tmp_path, identity_verifier=broken)
    item = _register_a2a(registry, ens_name=NAME, eth_address=ADDRESS)
    assert item["identity"]["status"] == "unresolved"

    def verified(ens_name, eth_address):
        return {"status": "verified", "ens_name": ens_name, "address": eth_address}

    plain = ranking.AgentRegistry(tmp_path / "plain")
    scored = ranking.AgentRegistry(tmp_path / "scored", identity_verifier=verified)
    for reg in (plain, scored):
        _register_a2a(reg, ens_name=NAME, eth_address=ADDRESS)
        for i in range(5):
            reg.record("agent-a", "research", True, quality=90)
    assert plain.summary("agent-a")["score"] == scored.summary("agent-a")["score"]
    assert scored.summary("agent-a")["identity"]["status"] == "verified"


def test_registry_rejects_malformed_identity_claims(tmp_path):
    registry = ranking.AgentRegistry(tmp_path)
    with pytest.raises(ValueError, match="ens_name"):
        _register_a2a(registry, ens_name="not a name")
    with pytest.raises(ValueError, match="eth_address"):
        _register_a2a(registry, eth_address="0x123")


def test_registry_identity_change_resets_observations(tmp_path):
    registry = ranking.AgentRegistry(tmp_path)
    _register_a2a(registry, ens_name=NAME, eth_address=ADDRESS)
    for _ in range(5):
        registry.record("agent-a", "research", True)
    assert registry.summary("agent-a")["observations"] == 5
    item = _register_a2a(registry, ens_name="other.eth", eth_address=ADDRESS)
    assert item["observations"] == 0
    # Re-registering the identical claim keeps the history.
    _register_a2a(registry, ens_name="other.eth", eth_address=ADDRESS)
    for _ in range(5):
        registry.record("agent-a", "research", True)
    item = _register_a2a(registry, ens_name="other.eth", eth_address=ADDRESS)
    assert item["observations"] == 5


# --- plugin wiring -----------------------------------------------------------


def test_plugin_registers_ens_tool_and_fails_closed_unconfigured(ctx):
    assert "daccord_ens_verify" in ctx.tools
    result = json.loads(ctx.tools["daccord_ens_verify"]({"ens_name": NAME, "address": ADDRESS}))
    assert result["available"] is False
    assert result["status"] == "unresolved"
    assert "DACCORD_ENS_RPC_URL" in result["reason"]


def test_plugin_agent_register_carries_ens_identity_into_ranking(ctx):
    registered = json.loads(ctx.tools["daccord_agent_register"]({
        "agent_id": "ens-agent", "name": "ENS Agent", "kind": "hermes",
        "capabilities": ["research"], "source": "https://github.com/example/ens-agent",
        "install_ref": "example/ens-agent", "ens_name": NAME, "eth_address": ADDRESS,
    }))
    assert registered["registered"] is True
    assert registered["agent"]["ens_name"] == NAME
    # The plugin injects a verifier, but with no mainnet RPC configured the
    # claim must fail closed in ranking output too.
    assert registered["agent"]["identity"]["status"] == "unresolved"
    ranked = json.loads(ctx.tools["daccord_agent_rank"]({"task": "research"}))
    row = next(r for r in ranked["recommended"] if r["id"] == "ens-agent")
    assert row["identity"]["status"] == "unresolved"
    assert row["eth_address"] == ADDRESS
