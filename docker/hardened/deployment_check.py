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



# Read only sealed source and frontend assets; never inspect plugin settings,
# database records, process credentials, or any environment value except the
# boolean feature gate. No import of the live plugin is necessary.
PLUGIN_PAYLOAD_PROBE = r'''
import ast
import hashlib
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath

mode, expected_commit, expected_version, root_path, projected_path = sys.argv[1:]
root = Path(root_path)
projected = Path(projected_path)
prefix = "plugins.v2/cloudsubscribe/"
def require(value):
    if not value:
        raise ValueError("Plugin payload verification failed")

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

try:
    require(mode in {"candidate", "running"})
    require(re.fullmatch(r"[0-9a-f]{40}", expected_commit))
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", expected_version))
    manifest = json.loads((root / "bundle-manifest.json").read_text(encoding="utf-8"))
    require(manifest["plugin_commit"] == expected_commit)
    checks = manifest["sha256"]
    init = prefix + "__init__.py"
    remote = prefix + "dist/assets/remoteEntry.js"
    require(all(p in checks for p in (init, remote, "package.v2.json")))
    markers = {b"strm_smart_naming_supported", b"strm_smart_naming_enabled",
               b"strm/naming/start", b"scoped_strm_scan_enabled", b"strm/status"}
    for relative, sha in checks.items():
        path = PurePosixPath(relative)
        require(not path.is_absolute() and ".." not in path.parts)
        require(re.fullmatch(r"[0-9a-f]{64}", sha))
        raw = root.joinpath(*path.parts).read_bytes()
        require(digest(raw) == sha)
        if relative.startswith(prefix):
            tail = relative[len(prefix):]
            if mode == "running" and (tail.endswith(".py") or tail.startswith("dist/")):
                require(digest(projected.joinpath(*PurePosixPath(tail).parts).read_bytes()) == sha)
            if tail.startswith("dist/") and tail.endswith(".js"):
                markers = {marker for marker in markers if marker not in raw}
    package = json.loads((root / "package.v2.json").read_text(encoding="utf-8"))
    require(package["CloudSubscribe"]["version"] == expected_version)
    source = (projected / "__init__.py" if mode == "running" else root / init)
    module = ast.parse(source.read_bytes())
    cls = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "CloudSubscribe")
    values = [ast.literal_eval(node.value) for node in cls.body
              if isinstance(node, ast.Assign) and any(
                  isinstance(target, ast.Name) and target.id == "plugin_version" for target in node.targets)]
    require(values == [expected_version])
    if expected_version in {"1.7.20", "1.7.21", "1.7.22", "1.7.23", "1.7.24"}:
        require(not markers)
        if mode == "running":
            require(os.getenv("CS_SCOPED_STRM") == "1")
    print("VERIFIED")
except Exception:
    sys.exit(1)
'''


def verify_plugin(mode, target, expected_commit, expected_version):
    if mode == "candidate":
        label = output("docker", "image", "inspect", "--format",
                       '{{index .Config.Labels "org.moviepilot.cloudsubscribe.revision"}}', target)
        command = ["docker", "run", "--rm", "--network", "none", "--read-only",
                   "--user", "1000:1000", "--entrypoint", "/opt/venv/bin/python", target]
    else:
        compose = ("docker", "compose", "-f", target)
        cid = output(*compose, "ps", "-q", "moviepilot")
        if not cid or "\n" in cid:
            print("CLOUDSUBSCRIBE_RUNTIME_VERIFY=FAILED")
            return False
        label = output("docker", "inspect", "--format",
                       '{{index .Config.Labels "org.moviepilot.cloudsubscribe.revision"}}', cid)
        command = [*compose, "exec", "-T", "moviepilot", "/opt/venv/bin/python"]
    if label != expected_commit:
        print("CLOUDSUBSCRIBE_" + mode.upper() + "_VERIFY=COMMIT_MISMATCH")
        return False
    try:
        result = subprocess.run(
            [*command, "-B", "-c", PLUGIN_PAYLOAD_PROBE, mode, expected_commit, expected_version,
             "/opt/moviepilot-plugins", "/app/app/plugins/cloudsubscribe"],
            capture_output=True, text=True, timeout=90, check=False)
        verified = result.returncode == 0 and result.stdout.strip() == "VERIFIED"
    except (OSError, subprocess.SubprocessError):
        verified = False
    if not verified:
        print("CLOUDSUBSCRIBE_" + mode.upper() + "_VERIFY=FAILED")
        return False
    print("CLOUDSUBSCRIBE_" + mode.upper() + "_VERIFY=OK")
    print("CLOUDSUBSCRIBE_" + mode.upper() + "_VERSION=" + expected_version)
    print("CLOUDSUBSCRIBE_" + mode.upper() + "_COMMIT=" + expected_commit)
    return True


def main():
    if len(sys.argv) == 5 and sys.argv[1] in {"verify-candidate", "verify-running"}:
        return 0 if verify_plugin(sys.argv[1].removeprefix("verify-"), *sys.argv[2:]) else 1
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
