import importlib.util
import pathlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def rf(tmp_path, monkeypatch):
    monkeypatch.setenv("DACCORD_DATA_DIR", str(tmp_path))
    for k in ("DACCORD_GUARD", "DACCORD_LEARN_ARGS", "DACCORD_FAIL_STREAK", "DACCORD_COOLDOWN", "DACCORD_LOOP_REPEAT", "DACCORD_LOOP_WINDOW", "DACCORD_ETH_RPC_URL", "DACCORD_ETH_PRIVATE_KEY", "DACCORD_ETH_SEND_ENABLED", "DACCORD_ETH_MAX_SEND_WEI", "DACCORD_X402_ENABLED", "DACCORD_X402_MAX_AMOUNT_USDC", "DACCORD_X402_NETWORK", "DACCORD_X402_RPC_URL", "DACCORD_ENS_RPC_URL"):
        monkeypatch.delenv(k, raising=False)
    spec = importlib.util.spec_from_file_location("daccord_plugin", ROOT / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod._reset_for_tests(tmp_path)
    return mod


class FakeCtx:
    def __init__(self):
        self.tools, self.hooks, self.commands, self.events = {}, {}, {}, []

    def register_tool(self, name, toolset, schema, handler):
        self.tools[name] = handler

    def register_hook(self, name, fn):
        self.hooks[name] = fn

    def register_command(self, name, handler, description=""):
        self.commands[name] = handler


@pytest.fixture
def ctx(rf):
    c = FakeCtx()
    rf.register(c)
    return c
