#!/usr/bin/env python3
"""Build-only transport for the pinned, signed upstream CloakBrowser release."""
from __future__ import annotations

import importlib.metadata
import os
from pathlib import Path
import re
import subprocess
import tempfile


class DownloadError(RuntimeError):
    pass


def fetch(url, destination):
    # Disable curlrc, not TLS verification. Standard proxy env is inherited.
    result = subprocess.run([
        "curl", "-q", "--fail", "--silent", "--show-error", "--location",
        "--http1.1", "--proto", "=https", "--proto-redir", "=https",
        "--retry", "3", "--retry-all-errors", "--retry-max-time", "120",
        "--connect-timeout", "20", "--max-time", "600",
        "--output", str(destination), url,
    ], capture_output=True)
    if result.returncode:
        destination.unlink(missing_ok=True)
        # Avoid exposing proxy credentials or signed redirect URLs in logs.
        raise DownloadError(f"Browser download failed (curl {result.returncode})")


def prepare(root, config, upstream, download=fetch):
    root = Path(root).resolve(strict=True)
    config.check_platform_available()
    version = config.get_chromium_version()
    name = config.get_archive_name()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){3,4}", version) or not re.fullmatch(r"cloakbrowser-linux-(?:x64|arm64)\.tar\.gz", name):
        raise ValueError("Unreviewed browser release or architecture")
    binary_dir = config.get_binary_dir(version)
    binary_path = config.get_binary_path(version)
    if (binary_dir.parent != root or binary_path.parent != binary_dir
            or binary_dir.exists() or binary_dir.is_symlink()):
        raise ValueError("Expected a fresh browser cache inside the image")
    bases = ("https://cloakbrowser.dev", "https://github.com/CloakHQ/cloakbrowser/releases/download")
    for index, base in enumerate(bases, 1):
        print(f"BROWSER_DOWNLOAD_SOURCE={index}/{len(bases)}", flush=True)
        with tempfile.TemporaryDirectory(prefix="mp-browser-") as work:
            work = Path(work)
            release = f"{base}/chromium-v{version}"
            manifest, signature, archive = (work / n for n in ("SHA256SUMS", "SHA256SUMS.sig", name))
            try:
                download(release + "/SHA256SUMS", manifest)
                download(release + "/SHA256SUMS.sig", signature)
            except DownloadError as error:
                print(str(error), flush=True)
                continue
            # Only the network transport is changed. Keep the pinned package's
            # signature and checksum verification, including version binding.
            raw = manifest.read_bytes()
            upstream._verify_signature(raw, signature.read_bytes())
            text = raw.decode("utf-8")
            if upstream._parse_manifest_version(text) != version:
                raise ValueError("Browser signed manifest version mismatch")
            expected = upstream._parse_checksums(text).get(name)
            if not expected or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
                raise ValueError("Browser archive missing from signed manifest")
            try:
                download(release + "/" + name, archive)
            except DownloadError as error:
                print(str(error), flush=True)
                continue
            upstream._verify_checksum(archive, expected.lower())
            upstream._extract_archive(archive, binary_dir, binary_path)
            binary = binary_path.resolve(strict=True)
            if not binary.is_relative_to(root) or not binary.is_file() or not os.access(binary, os.X_OK):
                raise ValueError("Verified browser executable missing")
            (root / "chrome").symlink_to(binary)
            print("BROWSER_SIGNATURE_AND_CHECKSUM=OK", flush=True)
            return
    raise DownloadError("Both official browser download sources failed")


def main():
    # Private upstream helper APIs are deliberately pinned to the reviewed release.
    if importlib.metadata.version("cloakbrowser") != "0.6.5":
        raise ValueError("Review browser build helper for the new CloakBrowser release")
    root = Path("/opt/mp-browser")
    root.mkdir(parents=True, exist_ok=True)
    os.environ["CLOAKBROWSER_CACHE_DIR"] = str(root)
    os.environ["CLOAKBROWSER_AUTO_UPDATE"] = "false"
    from cloakbrowser import config, download
    prepare(root, config, download)


if __name__ == "__main__":
    main()
