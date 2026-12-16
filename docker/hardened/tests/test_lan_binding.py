import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lan_binding as binding


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LAN_BIND", raising=False)
    state = tmp_path / "state"
    state.mkdir()
    compose = tmp_path / "compose.yaml"
    compose.write_text("services: {}\n")
    model = {"configured": "127.0.0.1", "existing": {}, "assigned": ["10.0.0.5", "10.0.0.6"], "calls": []}

    def command(*args):
        model["calls"].append(args)
        if args[:1] == ("ip",):
            return json.dumps([{"addr_info": [{"family": "inet", "local": v} for v in model["assigned"]]}])
        if "config" in args:
            return json.dumps({"services": {name: {"ports": [{"target": port, "published": str(port), "host_ip": model["configured"]} for port in ports]} for name, ports in binding.PORTS.items()}})
        if "ps" in args:
            return {"moviepilot": "a"*12, "emby": "b"*12}[args[-1]] if args[-1] in model["existing"] else ""
        if "inspect" in args:
            name = "moviepilot" if args[-1] == "a"*12 else "emby"
            ports = (3000, 9527) if name == "moviepilot" and model.get("legacy") else binding.PORTS[name]
            return json.dumps({f"{port}/tcp": [{"HostIp": model["existing"][name], "HostPort": str(port)}] for port in ports})
        raise AssertionError(args)

    monkeypatch.setattr(binding, "command", command)
    monkeypatch.setattr(binding, "detect_lan", lambda: "127.0.0.1")
    return compose, state, model


def test_explicit_persists_and_reused_across_invocations(setup, monkeypatch):
    compose, state, model = setup
    monkeypatch.setenv("LAN_BIND", "10.0.0.5")
    assert binding.choose(compose, state) == ("10.0.0.5", "EXPLICIT")
    path = state / ".lan-bind"
    assert path.read_text() == "10.0.0.5\n"
    assert path.stat().st_mode & 0o777 == 0o600
    monkeypatch.delenv("LAN_BIND")
    assert binding.choose(compose, state) == ("10.0.0.5", "SAVED")
    assert not any("config" in call or "ps" in call for call in model["calls"])
    monkeypatch.setenv("LAN_BIND", "10.0.0.6")
    assert binding.choose(compose, state) == ("10.0.0.6", "EXPLICIT")
    assert path.read_text() == "10.0.0.6\n"


def test_unrelated_dotenv_does_not_override_running_private_ports(setup):
    compose, state, model = setup
    (compose.parent / ".env").write_text("OTHER=fixture\n")
    model["existing"] = {"moviepilot": "10.0.0.5", "emby": "10.0.0.5"}
    assert binding.choose(compose, state) == ("10.0.0.5", "EXISTING")
    assert (compose.parent / ".env").read_text() == "OTHER=fixture\n"


@pytest.mark.parametrize("value", ["127.0.0.1", "10.0.0.6"])
def test_explicit_dotenv_respected_on_first_install(setup, value):
    compose, state, model = setup
    model["configured"] = value
    model["existing"] = {"moviepilot": "10.0.0.5", "emby": "10.0.0.5"}
    (compose.parent / ".env").write_text(f"LAN_BIND={value}\n")
    assert binding.choose(compose, state) == (value, "COMPOSE")


def test_fresh_ambiguous_interface_stays_loopback(setup):
    compose, state, model = setup
    assert binding.choose(compose, state) == ("127.0.0.1", "AUTO")


@pytest.mark.parametrize("value", ["0.0.0.0", "203.0.113.1", "10.0.0.9", "invalid"])
def test_reject_invalid_unassigned_or_public_bind(setup, monkeypatch, value):
    compose, state, model = setup
    monkeypatch.setenv("LAN_BIND", value)
    with pytest.raises(binding.BindError):
        binding.choose(compose, state)
    assert not (state / ".lan-bind").exists()


def test_saved_address_disappearing_does_not_fall_back(setup, monkeypatch):
    compose, state, model = setup
    monkeypatch.setenv("LAN_BIND", "10.0.0.5")
    binding.choose(compose, state)
    monkeypatch.delenv("LAN_BIND")
    model["assigned"].remove("10.0.0.5")
    with pytest.raises(binding.BindError):
        binding.choose(compose, state)
    assert (state / ".lan-bind").read_text() == "10.0.0.5\n"


def test_inconsistent_existing_ports_fail_closed(setup):
    compose, state, model = setup
    model["existing"] = {"moviepilot": "10.0.0.5", "emby": "127.0.0.1"}
    with pytest.raises(binding.BindError):
        binding.choose(compose, state)


def test_saved_symlink_not_followed_or_overwritten(setup, monkeypatch):
    compose, state, model = setup
    other = state / "other"
    other.write_text("keep")
    (state / ".lan-bind").symlink_to(other)
    monkeypatch.setenv("LAN_BIND", "10.0.0.5")
    with pytest.raises(OSError):
        binding.choose(compose, state)
    assert other.read_text() == "keep"


def test_migrate_native_only_9527_binding_without_public_exposure(setup):
    compose, state, model = setup
    model["existing"] = {"moviepilot": "10.0.0.5", "emby": "10.0.0.5"}
    model["legacy"] = True
    assert binding.choose(compose, state) == ("10.0.0.5", "EXISTING")
    assert binding.PORTS["moviepilot"] == (3000, 8097)
