#!/usr/bin/env python3
"""Cache official release assets on the host, verify and extract offline in Docker."""
from __future__ import annotations

import hashlib
import importlib.metadata
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile

# GitHub official release asset IDs, sizes and SHA-256 digests for 0.6.5.
RELEASES = {
    "x86_64": ("146.0.7680.177.5", "cloakbrowser-linux-x64.tar.gz", {
        "SHA256SUMS": (453348454, 216, "001ee369e3590dc27554f5284c0ea80308fc91c1799d1888ac238edf3fbd6330"),
        "SHA256SUMS.sig": (453348441, 88, "998cbd7dd0c8ab358cf23a908440ca032a32c6e4df22b91316c9161b57ee015f"),
        "cloakbrowser-linux-x64.tar.gz": (425794025, 216890134, "4a12bcde95fa1bb1beef2b41ab5e5c27c36be78e3be3d0dac8c64d705216670e"),
    }),
    "aarch64": ("146.0.7680.177.3", "cloakbrowser-linux-arm64.tar.gz", {
        "SHA256SUMS": (453348484, 219, "69f737cead449bf19bacd1d1ed8adfabb5f252809263e7833359f1e9a39920f7"),
        "SHA256SUMS.sig": (453348476, 88, "625888bd0c5c2b246f07fb02f33e7f5b68b714a00fa869ad35b6e1a4fa7c3f81"),
        "cloakbrowser-linux-arm64.tar.gz": (398043279, 208053005, "8b71ce53b4fd131327331a31fba3835d71882d19bfaabde78dd0f5390bd16f45"),
    }),
}


class DownloadError(RuntimeError):
    pass


def release():
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(platform.machine(), platform.machine())
    if platform.system() != "Linux" or arch not in RELEASES:
        raise ValueError("Unsupported browser build platform")
    return RELEASES[arch]


def matches(path, asset):
    _, size, digest = asset
    if path.is_symlink():
        raise ValueError("Browser asset must not be a symlink")
    if not path.is_file() or path.stat().st_size != size:
        return False
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest() == digest


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise ValueError("Browser cache must be an owner-only directory")


def fetch(url, destination, size, api=False):
    # Small manifests fail quickly. Large files abort on a stalled connection.
    args = ["curl", "-q", "--fail", "--silent", "--show-error", "--location",
            "--http1.1", "--proto", "=https", "--proto-redir", "=https",
            "--connect-timeout", "8", "--max-time", "20" if size < 4096 else "600",
            "--max-filesize", str(max(size, 65536)), "--output", str(destination)]
    if size >= 4096:
        args += ["--speed-limit", "16384", "--speed-time", "20"]
    if api:
        args += ["--header", "Accept: application/octet-stream"]
    result = subprocess.run([*args, url], capture_output=True)
    if result.returncode:
        destination.unlink(missing_ok=True)
        raise DownloadError(f"curl exit {result.returncode}")


def prefetch(cache, stage, selected, download=fetch):
    version, archive_name, assets = selected
    private_directory(cache)
    cache = cache / version
    private_directory(cache)
    stage.mkdir(mode=0o700)
    for name, asset in assets.items():
        cached = cache / name
        if not matches(cached, asset):
            aid, size, _ = asset
            candidates = [
                (f"https://api.github.com/repos/CloakHQ/cloakbrowser/releases/assets/{aid}", True),
                (f"https://github.com/CloakHQ/cloakbrowser/releases/download/chromium-v{version}/{name}", False),
                (f"https://cloakbrowser.dev/chromium-v{version}/{name}", False),
            ]
            with tempfile.TemporaryDirectory(prefix=".download-", dir=cache) as work:
                temp = Path(work) / name
                for index, (url, api) in enumerate(candidates, 1):
                    print(f"BROWSER_FETCH={name} SOURCE={index}/{len(candidates)}", flush=True)
                    try:
                        download(url, temp, size, api)
                    except DownloadError as error:
                        print(f"BROWSER_FETCH_FAILED={error}", flush=True)
                        continue
                    if matches(temp, asset):
                        temp.chmod(0o600)
                        temp.replace(cached)
                        break
                    # The asset API can return JSON metadata instead of bytes.
                    # Never cache an unexpected response; try another official URL.
                    print("BROWSER_ASSET_DIGEST_MISMATCH", flush=True)
                    temp.unlink(missing_ok=True)
                else:
                    raise DownloadError(f"Unable to obtain verified {name}; Docker build not started")
        else:
            print(f"BROWSER_CACHE_HIT={name}", flush=True)
        try:
            os.link(cached, stage / name)
        except OSError:
            shutil.copyfile(cached, stage / name)
    print("BROWSER_ARTIFACTS_READY=YES", flush=True)


def install(root, stage, selected, config, upstream):
    version, name, assets = selected
    root = root.resolve(strict=True)
    config.check_platform_available()
    if config.get_chromium_version() != version or config.get_archive_name() != name:
        raise ValueError("Review browser release pins for this package/platform")
    for filename, asset in assets.items():
        if not matches(stage / filename, asset):
            raise ValueError("Missing or changed pinned browser asset")
    raw = (stage / "SHA256SUMS").read_bytes()
    upstream._verify_signature(raw, (stage / "SHA256SUMS.sig").read_bytes())
    manifest = raw.decode("utf-8")
    if upstream._parse_manifest_version(manifest) != version:
        raise ValueError("Browser signed manifest version mismatch")
    expected = upstream._parse_checksums(manifest).get(name)
    if not expected or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ValueError("Browser archive missing from signed manifest")
    if expected.lower() != assets[name][2]:
        raise ValueError("Signed archive digest disagrees with pinned release")
    archive = stage / name
    upstream._verify_checksum(archive, expected.lower())
    binary_dir = config.get_binary_dir(version)
    binary_path = config.get_binary_path(version)
    if (binary_dir.parent != root or binary_path.parent != binary_dir
            or binary_dir.exists() or binary_dir.is_symlink()):
        raise ValueError("Expected a fresh browser cache inside the image")
    upstream._extract_archive(archive, binary_dir, binary_path)
    binary = binary_path.resolve(strict=True)
    if not binary.is_relative_to(root) or not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("Verified browser executable missing")
    (root / "chrome").symlink_to(binary)
    print("BROWSER_SIGNATURE_AND_CHECKSUM=OK", flush=True)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "prefetch":
        cache = Path("/var/cache") if os.geteuid() == 0 else Path.home() / ".cache"
        prefetch(cache / "moviepilot-local" / "browser", Path(sys.argv[2]), release())
        return
    if len(sys.argv) != 3 or sys.argv[1] != "install":
        raise SystemExit("Usage: prepare_browser.py prefetch|install DIRECTORY")
    if importlib.metadata.version("cloakbrowser") != "0.6.5":
        raise ValueError("Review browser build helper for the new CloakBrowser release")
    root = Path("/opt/mp-browser")
    root.mkdir(parents=True, exist_ok=True)
    os.environ["CLOAKBROWSER_CACHE_DIR"] = str(root)
    os.environ["CLOAKBROWSER_AUTO_UPDATE"] = "false"
    from cloakbrowser import config, download
    install(root, Path(sys.argv[2]), release(), config, download)


if __name__ == "__main__":
    main()
