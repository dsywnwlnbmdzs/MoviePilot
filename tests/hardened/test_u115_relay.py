"""Exercise the actual authorization method bodies with a synthetic transport.

The AST extraction avoids loading unrelated optional cloud SDKs and never connects
to a real authorization service. Full storage-session integration is separate.
"""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
KEY = "U115_OAUTH_RELAY_ENABLED"


def methods(value):
    source = ROOT / "app/modules/filemanager/storages/u115.py"
    owner = next(n for n in ast.parse(source.read_text()).body
                 if isinstance(n, ast.ClassDef) and n.name == "U115Pan")
    nodes = [n for n in owner.body if isinstance(n, ast.FunctionDef)
             and n.name in {"generate_auth_url", "__check_oauth_login"}]
    for node in nodes:
        node.decorator_list = []
    ns = {
        "get_runtime_setting": lambda key, default=None: (
            value if key == KEY else "https://relay.example.test"),
        "HttpRequestError": RuntimeError,
        "time": SimpleNamespace(time=lambda: 10),
        "logger": Mock(),
    }
    exec(compile(ast.Module(body=[ast.ImportFrom(module="__future__", names=[
        ast.alias(name="annotations")], level=0), *nodes], type_ignores=[]),
        str(source), "exec"), ns)
    return ns


@pytest.mark.parametrize("value", [False, None, "false", "true", 1])
def test_disabled_never_contacts_relay(value):
    m = methods(value)
    owner = SimpleNamespace(_auth_state={"state": "pending"}, _request_utils=Mock(), set_config=Mock())
    for name in ("generate_auth_url", "__check_oauth_login"):
        assert m[name](owner)[0] == {}
        assert not owner._auth_state
    owner._request_utils.get_res.assert_not_called()
    owner.set_config.assert_not_called()


def test_enabled_relay_and_disable_while_pending():
    m = methods(True)
    owner = SimpleNamespace(_auth_state={}, _request_utils=Mock(), set_config=Mock())
    owner._request_utils.get_res.return_value.json.return_value = {
        "success": True, "data": {"auth_url": "https://relay.example.test/login", "state": "synthetic"}}
    result, error = m["generate_auth_url"](owner)
    assert result["state"] == "synthetic" and not error
    owner._request_utils.get_res.assert_called_once()
    owner._request_utils.reset_mock()
    assert methods(False)["__check_oauth_login"](owner)[0] == {}
    assert not owner._auth_state
    owner._request_utils.get_res.assert_not_called()


def test_off_does_not_clear_official_device_state():
    owner = SimpleNamespace(_auth_state={"uid": "synthetic", "sign": "test"}, _request_utils=Mock())
    assert methods(False)["generate_auth_url"](owner)[0] == {}
    assert owner._auth_state == {"uid": "synthetic", "sign": "test"}
    owner._request_utils.get_res.assert_not_called()
