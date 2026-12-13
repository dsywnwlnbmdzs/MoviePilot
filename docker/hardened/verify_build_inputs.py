"""Offline build checks. These verify reviewed inputs, not their trustworthiness."""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import sys
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def distributions():
    return {canonicalize_name(d.metadata["Name"]): d.version for d in metadata.distributions() if d.metadata.get("Name")}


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
