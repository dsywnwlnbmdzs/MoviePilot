#!/usr/bin/env python3
"""Choose and persist a private deployment address; never source dotenv files."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from deployment_check import detect_lan, PRIVATE_V4

PORTS = {"moviepilot": (3000, 9527), "emby": (8096,)}


class BindError(ValueError):
    pass


def command(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, check=True,
                              timeout=15).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise BindError("Unable to inspect local deployment; set LAN_BIND explicitly.") from None


def parse_json(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        raise BindError("Invalid local deployment information.") from None


def validate(value):
    try:
        address = ipaddress.IPv4Address(value)
    except (ValueError, TypeError):
        raise BindError("LAN_BIND must be a private IPv4 address or loopback.") from None
    if str(address) == "127.0.0.1":
        return str(address)
    if not any(address in network for network in PRIVATE_V4):
        raise BindError("LAN_BIND must be a private IPv4 address or loopback.")
    interfaces = parse_json(command("ip", "-j", "-4", "addr", "show", "up"))
    if not isinstance(interfaces, list) or not any(
            info.get("family") == "inet" and info.get("local") == str(address)
            for interface in interfaces for info in interface.get("addr_info", [])):
        raise BindError("Selected LAN_BIND is no longer assigned locally; set LAN_BIND explicitly.")
    return str(address)


def one_address(values):
    if len(values) != 1:
        raise BindError("Media ports have inconsistent bindings; set LAN_BIND explicitly.")
    return next(iter(values))


def configured_binding(compose):
    config = parse_json(command(*compose, "config", "--format", "json"))
    addresses = set()
    try:
        for name, ports in PORTS.items():
            entries = config["services"][name]["ports"]
            for port in ports:
                matches = [entry for entry in entries if str(entry.get("target")) == str(port)
                           and str(entry.get("published")) == str(port)
                           and entry.get("protocol", "tcp") == "tcp"]
                if len(matches) != 1:
                    raise BindError("Unexpected Compose port configuration.")
                addresses.add(matches[0].get("host_ip") or "0.0.0.0")
    except (KeyError, TypeError, AttributeError):
        raise BindError("Unexpected Compose port configuration.") from None
    return one_address(addresses)


def dotenv_has_binding(compose_file):
    for path in {Path.cwd() / ".env", compose_file.parent / ".env"}:
        if path.is_file():
            if any(re.match(r"^\s*(?:export\s+)?LAN_BIND\s*[=:]", line)
                   for line in path.read_text(encoding="utf-8").splitlines()):
                return True
    return False


def existing_binding(compose):
    addresses = set()
    for name, ports in PORTS.items():
        container_id = command(*compose, "ps", "-a", "-q", name)
        if not container_id:
            continue
        if not re.fullmatch(r"[a-f0-9]{12,64}", container_id):
            raise BindError("Ambiguous media service container.")
        bindings = parse_json(command("docker", "inspect", "--format",
                                      "{{json .HostConfig.PortBindings}}", container_id))
        try:
            for port in ports:
                # During the one-time migration, the installed MP container may
                # still publish 8097 instead of the native 9527 listener.
                if name == "moviepilot" and port == 9527 and "9527/tcp" not in bindings:
                    port = 8097
                entries = bindings[f"{port}/tcp"]
                if len(entries) != 1 or entries[0].get("HostPort") != str(port):
                    raise BindError("Unexpected existing media port binding.")
                addresses.add(entries[0].get("HostIp") or "0.0.0.0")
        except (KeyError, TypeError, AttributeError):
            raise BindError("Unexpected existing media port binding.") from None
    return one_address(addresses) if addresses else None


def read_saved(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > 64):
            raise BindError("Invalid saved LAN_BIND permissions or format.")
        value = os.read(fd, 65).decode("ascii").strip()
        if not value:
            raise BindError("Empty saved LAN_BIND; review the deployment state.")
        return value
    finally:
        os.close(fd)


def persist(path, value):
    fd, temporary = tempfile.mkstemp(prefix=".lan-bind-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(value + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def choose(compose_file, state_dir):
    compose_file = Path(compose_file).absolute()
    state_dir = Path(state_dir).absolute()
    if not state_dir.is_dir() or state_dir.is_symlink():
        raise BindError("Invalid deployment state directory.")
    path = state_dir / ".lan-bind"
    saved = read_saved(path)
    explicit = os.environ.get("LAN_BIND", "").strip()
    if explicit:
        selected, source = explicit, "EXPLICIT"
    elif saved is not None:
        selected, source = saved, "SAVED"
    else:
        compose = ("docker", "compose", "-f", str(compose_file))
        configured = configured_binding(compose)
        if configured != "127.0.0.1" or dotenv_has_binding(compose_file):
            selected, source = configured, "COMPOSE"
        else:
            previous = existing_binding(compose)
            if previous is not None:
                selected, source = previous, "EXISTING"
            else:
                selected, source = detect_lan(), "AUTO"
    selected = validate(selected)
    if selected != saved:
        persist(path, selected)
    return selected, source


def main():
    if len(sys.argv) != 3:
        return 2
    try:
        value, source = choose(sys.argv[1], sys.argv[2])
    except (OSError, UnicodeError, BindError):
        print("LAN_BIND_SELECTION=FAILED; review saved settings or set LAN_BIND explicitly.", file=sys.stderr)
        return 1
    print(f"LAN_BIND_SOURCE={source}", file=sys.stderr)
    # The actual address is captured by the build script, not written to its log.
    print(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
