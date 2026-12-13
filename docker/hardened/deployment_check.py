#!/usr/bin/env python3
"""Local deployment checks; no account requests and no sensitive output."""
from __future__ import annotations

import ipaddress
import json
import subprocess
import sys
import time
from pathlib import Path

PRIVATE_V4 = tuple(ipaddress.ip_network(net) for net in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))


def output(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=8, check=True)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def private_bind(routes, interfaces):
    """Only select an unambiguous RFC1918 address on the default interface."""
    try:
        devices = {route["dev"] for route in routes if route.get("dev")}
        if len(devices) != 1:
            return "127.0.0.1"
        device = next(iter(devices))
        addresses = {
            ipaddress.IPv4Address(info["local"])
            for interface in interfaces if interface.get("ifname") == device
            for info in interface.get("addr_info", [])
            if info.get("family") == "inet" and info.get("scope") == "global"
        }
        if len(addresses) == 1:
            address = next(iter(addresses))
            if any(address in network for network in PRIVATE_V4):
                return str(address)
    except (ValueError, TypeError, KeyError):
        pass
    return "127.0.0.1"


def detect_lan():
    try:
        return private_bind(json.loads(output("ip", "-j", "-4", "route", "show", "default")),
                            json.loads(output("ip", "-j", "-4", "addr", "show", "up")))
    except (ValueError, TypeError):
        return "127.0.0.1"


def probe(compose_file):
    compose = ("docker", "compose", "-f", str(compose_file))
    mp_id = output(*compose, "ps", "-q", "moviepilot")
    emby_id = output(*compose, "ps", "-q", "emby")
    if not mp_id or not emby_id or "\n" in mp_id or "\n" in emby_id:
        return False, False, False
    mp = output("docker", "inspect", "--format", "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}", mp_id)
    mp_ready = mp == "running healthy"
    if not mp_ready:
        return False, False, False
    installed = output(*compose, "exec", "-T", "moviepilot", "sh", "-c",
                       'test -f /app/app/plugins/cloudsubscribe/__init__.py && '
                       'test -f /app/app/plugins/cloudsubscribe/dist/assets/remoteEntry.js && printf OK') == "OK"
    # The service is internal; Docker client proxy injection and curlrc must
    # not route the readiness check through an external HTTP proxy.
    raw = output(*compose, "exec", "-T", "moviepilot", "curl", "-q", "--noproxy", "*", "-fsS", "--max-time", "4",
                 "http://emby:8096/emby/System/Info/Public")
    try:
        info = json.loads(raw)
        emby_ready = isinstance(info, dict) and bool(info.get("Id")) and bool(info.get("Version"))
    except (ValueError, TypeError):
        emby_ready = False
    return mp_ready, installed, emby_ready


def wait_ready(check, *, timeout=240, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + timeout
    status = (False, False, False)
    while True:
        status = check()
        if all(status) or clock() >= deadline:
            return status
        sleep(min(3, max(0, deadline - clock())))


def main():
    if sys.argv[1:] == ["lan"]:
        print(detect_lan())
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "wait":
        status = wait_ready(lambda: probe(Path(sys.argv[2])))
        for label, ready in zip(("MP_READY", "CLOUDSUBSCRIBE_FILES", "EMBY_READY"), status):
            print(f"{label}={'YES' if ready else 'NO'}")
        if not all(status):
            print("STARTUP_CHECK=FAILED; containers retained for diagnosis, previous image retained.", file=sys.stderr)
            return 1
        print("STARTUP_CHECK=OK")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
