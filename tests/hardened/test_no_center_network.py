"""Exercise the exact guarded source methods without booting MP or using a network."""
import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def method(path, name, *args, bindings=None):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    assert len(nodes) == 1, name
    node = nodes[0]
    node.decorator_list = []
    # Postpone annotations: load just the production function, without imports.
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        node,
    ], type_ignores=[])
    namespace = {"hardened_enabled": lambda: True}
    namespace.update(bindings or {})
    exec(compile(ast.fix_missing_locations(module), path, "exec"), namespace)
    result = namespace[name](*args)
    if asyncio.iscoroutine(result):
        result = asyncio.run(result)
    return result


@pytest.mark.parametrize("name, extra", [
    ("_get", ("https://example.invalid",)),
    ("_async_get", ("https://example.invalid",)),
    ("_post_json", ("https://example.invalid", {})),
    ("_async_post_json", ("https://example.invalid", {})),
    ("_delete", ("https://example.invalid",)),
    ("_async_delete", ("https://example.invalid",)),
])
def test_center_transport_returns_before_accessing_network(name, extra):
    assert method("app/adapters/external/server.py", name, object(), *extra) is None


@pytest.mark.parametrize("name", ["get_github_user", "async_get_github_user"])
def test_no_runtime_github_identity_lookup(name):
    assert method("app/adapters/external/server.py", name, object()) == ""


def test_no_external_notification_relay():
    with pytest.raises(ValueError, match="disables external"):
        method("app/adapters/external/server.py", "relay_push", "https://example.invalid",
               "synthetic", "POST", "messages", {})


@pytest.mark.parametrize("name", ["user_auth", "check_auth"])
def test_no_startup_pt_authentication(name):
    assert method("app/startup/initializers/modules.py", name) is None


@pytest.mark.parametrize("name, endpoint, response, expected", [
    ("generate_auth_url", "/u115/auth_url",
     {"success": True, "data": {"auth_url": "https://example.invalid/login", "state": "fixture"}},
     {"authUrl": "https://example.invalid/login", "state": "fixture"}),
    ("__check_oauth_login", "/u115/token", {"status": "pending"},
     {"status": 0, "tip": "等待用户授权"}),
])
def test_native_115_relay_remains_available(name, endpoint, response, expected):
    calls = []

    def get_res(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(json=lambda: response)

    owner = SimpleNamespace(_auth_state={"state": "fixture"},
                            _request_utils=SimpleNamespace(get_res=get_res))
    result, error = method(
        "app/modules/filemanager/storages/u115.py", name, owner,
        bindings={"get_runtime_setting": lambda key: "https://example.invalid"},
    )
    assert not error and result == expected
    assert calls == ["https://example.invalid" + endpoint]
