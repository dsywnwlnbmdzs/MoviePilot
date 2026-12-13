import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("deployment_check", Path(__file__).resolve().parents[1] / "deployment_check.py")
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)


def interface(name, *addresses):
    return {"ifname": name, "addr_info": [
        {"family": "inet", "scope": "global", "local": address} for address in addresses
    ]}


@pytest.mark.parametrize("address,expected", [
    ("192.168.3.2", "192.168.3.2"), ("10.0.0.2", "10.0.0.2"),
    ("172.20.1.3", "172.20.1.3"), ("203.0.113.2", "127.0.0.1"),
    ("100.64.1.2", "127.0.0.1"), ("169.254.1.2", "127.0.0.1"),
])
def test_only_private_default_interface(address, expected):
    assert checks.private_bind([{"dev": "eth0"}], [
        interface("eth0", address), interface("docker0", "172.17.0.1")]) == expected


def test_ambiguous_or_missing_interface_is_localhost():
    assert checks.private_bind([{"dev": "eth0"}, {"dev": "eth1"}], [
        interface("eth0", "192.168.3.2"), interface("eth1", "10.0.0.2")]) == "127.0.0.1"
    assert checks.private_bind([{"dev": "eth0"}], [interface("eth0", "192.168.3.2", "192.168.3.3")]) == "127.0.0.1"
    assert checks.private_bind([], [interface("docker0", "172.17.0.1")]) == "127.0.0.1"


@pytest.mark.parametrize("health,plugin,emby,expected", [
    ("running healthy", "OK", {"Id": "fixture", "Version": "4.9"}, (True, True, True)),
    ("running starting", "OK", {"Id": "fixture", "Version": "4.9"}, (False, False, False)),
    ("running healthy", "", {"Id": "fixture", "Version": "4.9"}, (True, False, True)),
    ("running healthy", "OK", {"message": "not ready"}, (True, True, False)),
])
def test_probe(monkeypatch, health, plugin, emby, expected):
    calls = []
    def output(*args):
        calls.append(args)
        if "ps" in args:
            return args[-1] + "-fixture"
        if "inspect" in args:
            return health
        if "sh" in args:
            return plugin
        if "curl" in args:
            return json.dumps(emby)
        raise AssertionError(args)
    monkeypatch.setattr(checks, "output", output)
    assert checks.probe("compose.yaml") == expected
    assert not any("logs" in call for call in calls)


def test_wait_for_both_services():
    states = iter([(False, False, False), (True, True, False), (True, True, True)])
    now = [0]
    assert checks.wait_ready(lambda: next(states), timeout=10, clock=lambda: now[0],
                             sleep=lambda t: now.__setitem__(0, now[0] + t)) == (True, True, True)
    assert now[0] == 6


def test_wait_times_out_without_success():
    now = [0]
    status = (True, False, False)
    assert checks.wait_ready(lambda: status, timeout=5, clock=lambda: now[0],
                             sleep=lambda t: now.__setitem__(0, now[0] + t)) == status
    assert now[0] == 5
