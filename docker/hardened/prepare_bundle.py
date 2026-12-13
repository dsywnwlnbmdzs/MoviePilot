#!/usr/bin/env python3
"""Assemble only CloudSubscribe from a pinned local Git commit and built UI.
No network, no runtime installs, no modification of either source checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

PLUGIN = "CloudSubscribe"
PREFIX = "plugins.v2/cloudsubscribe/"


def git(repo, *args):
    env = {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-c", "protocol.allow=never", "-C", str(repo), *args],
                          check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env).stdout


def safe_relative(name):
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\\" in name or any(ord(c) < 32 for c in name):
        raise ValueError("Unsafe bundle path")
    return path


def tracked_tree(repo, commit, target):
    for record in git(repo, "ls-tree", "-rz", commit, "--", PREFIX).split(b"\0"):
        if not record:
            continue
        header, name = record.split(b"\t", 1)
        mode, kind, sha = header.decode("ascii").split()
        name = name.decode("utf-8")
        path = safe_relative(name)
        if not name.startswith(PREFIX) or kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError("Unsupported Git entry in plugin bundle")
        if any(part in {"__pycache__", ".git", "node_modules"} for part in path.parts):
            raise ValueError("Unexpected cache or repository data in plugin source")
        output = target.joinpath(*path.parts)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(git(repo, "cat-file", "blob", sha))
        output.chmod(0o755 if mode == "100755" else 0o644)


def copy_frontend(dist, target):
    dist = Path(dist)
    if not dist.is_dir() or dist.is_symlink():
        raise ValueError("Built frontend directory missing")
    if target.exists():
        raise ValueError("Source contains prebuilt frontend; review instead of replacing")
    if not (dist / "assets/remoteEntry.js").is_file():
        raise ValueError("Frontend build has no federation entry")
    for path in sorted(dist.rglob("*")):
        if path.is_symlink():
            raise ValueError("Frontend bundle contains a symlink")
        relative = safe_relative(path.relative_to(dist).as_posix())
        dest = target.joinpath(*relative.parts)
        if path.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
        elif stat.S_ISREG(path.stat().st_mode):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
            dest.chmod(0o644)
        else:
            raise ValueError("Frontend bundle contains a special file")


def assemble(repo, commit, dist, output):
    repo, output = Path(repo), Path(output)
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Supply an exact 40-character Git commit")
    if git(repo, "rev-parse", "--verify", commit + "^{commit}").decode().strip() != commit:
        raise ValueError("Plugin commit mismatch")
    if output.exists() or output.is_symlink():
        raise ValueError("Output must be a new directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".mp-plugin-bundle-", dir=output.parent))
    try:
        tracked_tree(repo, commit, temp)
        plugin = temp / PREFIX
        init = plugin / "__init__.py"
        if not init.is_file() or not (plugin / "requirements.txt").is_file():
            raise ValueError("Plugin source or requirements missing")
        index = json.loads(git(repo, "show", commit + ":package.v2.json"))
        metadata = index.get(PLUGIN)
        if not isinstance(metadata, dict) or not metadata.get("version"):
            raise ValueError("CloudSubscribe index entry missing")
        match = re.search(r'^\s*plugin_version\s*=\s*[\"\']([^\"\']+)[\"\']', init.read_text(encoding="utf-8"), re.M)
        if not match or match.group(1) != metadata["version"]:
            raise ValueError("Plugin/index version mismatch")
        # Local package only; the catalog must not prefer a remote release.
        metadata = {**metadata, "release": False, "icon": ""}
        (temp / "package.v2.json").write_text(json.dumps({PLUGIN: metadata}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        copy_frontend(dist, plugin / "dist")
        manifest = {path.relative_to(temp).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in sorted(temp.rglob("*")) if path.is_file()}
        (temp / "bundle-manifest.json").write_text(json.dumps({"plugin_commit": commit, "sha256": manifest}, indent=2) + "\n", encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise ValueError("Output appeared during assembly")
        temp.rename(output)
    finally:
        if temp.exists():
            shutil.rmtree(temp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-repo", type=Path, required=True)
    parser.add_argument("--plugin-commit", required=True)
    parser.add_argument("--frontend-dist", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    assemble(args.plugin_repo, args.plugin_commit, args.frontend_dist, args.output)
    print("LOCAL_PLUGIN_BUNDLE=OK")
