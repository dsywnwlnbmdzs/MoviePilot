"""Offline build checks. These verify reviewed inputs, not their trustworthiness."""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import os
import stat
import subprocess
import sys
from itertools import chain
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def distributions():
    return {canonicalize_name(d.metadata["Name"]): d.version for d in metadata.distributions() if d.metadata.get("Name")}


def check_crcmod_replacement():
    # Match the reviewed upstream lock, not an arbitrary distribution alias.
    from crcmod.crcmod import _usingExtension
    from crcmod import mkCrcFun
    import oss2

    if not _usingExtension:
        raise ValueError("MP native crcmod implementation unavailable")
    crc32 = mkCrcFun(0x104C11DB7, initCrc=0, rev=True, xorOut=0xFFFFFFFF)
    if crc32(b"123456789") != 0xCBF43926:
        raise ValueError("MP crcmod replacement failed CRC-32 self-test")


def verify_dependencies():
    installed = distributions()
    if "crcmod-plus" in installed and "crcmod" in installed:
        raise ValueError("Legacy crcmod must not overwrite MP's crcmod-plus implementation")
    # The upstream project intentionally excludes oss2 -> crcmod and installs
    # crcmod-plus instead. uv pip check reads the original wheel METADATA.
    result = subprocess.run(["uv", "pip", "check", "--python", sys.executable,
                             "--color", "never", "--no-config", "--offline"],
                            capture_output=True, text=True)
    output = result.stdout + "\n" + result.stderr
    print(output.strip())
    if result.returncode == 0:
        return
    diagnostics = [line.strip() for line in output.splitlines()
                   if line.strip() and not line.strip().startswith(("Using Python ", "Checked "))]
    if (result.returncode != 1 or sorted(diagnostics) != sorted([
            "Found 1 incompatibility",
            "The package `oss2` requires `crcmod>=1.7`, but it's not installed",
        ]) or installed.get("oss2") != "2.19.1" or installed.get("crcmod-plus") != "2.3.1"):
        raise ValueError("Unexpected Python dependency check failure")
    check_crcmod_replacement()
    print("DEPENDENCY_CHECK=OK (reviewed oss2/crcmod-plus compatibility)")


def seal_permissions(*roots):
    """Only change modes that need correction; unchanged lower-layer files stay shared."""
    changed = 0
    for directory in roots:
        root = Path(directory)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Invalid permissions root")
        for path in chain((root,), root.rglob("*")):
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                continue
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise ValueError("Unexpected special file in image dependencies")
            if info.st_uid != os.geteuid():
                raise ValueError("Image dependency is not owned by the build user")
            mode = stat.S_IMODE(info.st_mode)
            wanted = (mode | 0o444) & ~0o022
            if stat.S_ISDIR(info.st_mode) or mode & 0o111:
                wanted |= 0o111
            if wanted != mode:
                path.chmod(wanted)
                changed += 1
    print(f"IMAGE_PERMISSION_CHANGES={changed}", flush=True)


def verify_tree(root, manifest, exempt=()):
    root = Path(root)
    if root.is_symlink() or not root.is_dir() or not isinstance(manifest, dict):
        raise ValueError("Invalid build input tree")
    actual = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("Build input contains a symlink")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("Build input contains a special file")
        rel = path.relative_to(root).as_posix()
        if rel not in exempt:
            with path.open("rb") as stream:
                actual[rel] = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != manifest:
        raise ValueError("Build input digest or inventory mismatch")


def main():
    mode, *args = sys.argv[1:]
    if mode == "bundle":
        root = Path(args[0])
        manifest = json.loads((root / "bundle-manifest.json").read_text())
        if not args[1] or manifest["plugin_commit"] != args[1]:
            raise ValueError("Plugin commit mismatch")
        verify_tree(root, manifest["sha256"], ("bundle-manifest.json",))
        index = json.loads((root / "package.v2.json").read_text())
        if set(index) != {"CloudSubscribe"} or index["CloudSubscribe"].get("release"):
            raise ValueError("Unexpected local plugin index")
        if not (root / "plugins.v2/cloudsubscribe/dist/assets/remoteEntry.js").is_file():
            raise ValueError("Missing compiled plugin UI")
    elif mode == "browser":
        manifest = json.loads(Path(args[1]).read_text())
        verify_tree(args[0], manifest["sha256"])
    elif mode == "snapshot":
        Path(args[0]).write_text(json.dumps(distributions()))
    elif mode == "constraints":
        Path(args[0]).write_text("".join(f"{name}=={version}\n" for name, version in sorted(distributions().items())))
    elif mode == "validate-requirements":
        for line in Path(args[0]).read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            req = Requirement(line)
            if req.url:
                raise ValueError("Direct URL plugin requirements not allowed")
    elif mode == "dependency-check":
        verify_dependencies()
    elif mode == "seal-permissions":
        seal_permissions(*args)
    elif mode == "compare":
        current = distributions()
        base = json.loads(Path(args[0]).read_text())
        if any(current.get(name) != version for name, version in base.items()):
            raise ValueError("Plugin wheels modified base MP dependency versions")
    elif mode == "requirements":
        installed = distributions()
        for line in Path(args[0]).read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            req = Requirement(line)
            if req.url:
                raise ValueError("Direct URL plugin requirements not allowed")
            if req.marker and not req.marker.evaluate():
                continue
            if not req.specifier.contains(installed.get(canonicalize_name(req.name), "0"), prereleases=True) or canonicalize_name(req.name) not in installed:
                raise ValueError("A required plugin distribution is missing or incompatible")
    else:
        raise ValueError("Unknown build check")


if __name__ == "__main__":
    main()
