"""Exercise the exact guarded source methods without booting MP or using a network."""
import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def method(path, name, *args):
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


@pytest.mark.parametrize("name", ["generate_auth_url", "__check_oauth_login"])
def test_no_native_115_authorization_relay(name):
    result, error = method("app/modules/filemanager/storages/u115.py", name, SimpleNamespace())
    assert result == {} and "CloudSubscribe" in error
