"""Fetch pinned public amd64 manifests via the build proxy without touching dockerd settings."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

NODE_MANIFEST = "sha256:1471ea646673136b8308550ac14b36d847ffb21c24bc31828279e443c924e488"
NODE_ID = "sha256:63f353576d0e76c02b332bae8d4ed04b7a99bd6645904072043c117986ef5e7c"
NODE_LOCAL = "moviepilot-local:node-22.16.0-63f353576d0e"
MEDIA = "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"


def local_base(lock):
    return "moviepilot-local:official-" + lock["id"][7:23]


def download(url, path, bearer="", accept="*/*"):
    proxy = os.environ.get("https_proxy")
    if not proxy:
        raise ValueError("Proxy missing")
    env = dict(os.environ, https_proxy=proxy, HTTPS_PROXY=proxy, NO_PROXY="", no_proxy="")
    headers = "Accept: " + accept + "\n"
    if bearer:
        if not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", bearer):
            raise ValueError("Invalid registry challenge")
        headers += "Authorization: Bearer " + bearer + "\n"
    result = subprocess.run(["curl", "-q", "--proto", "=https", "--proto-redir", "=https",
                             "--location", "--noproxy", "", "--fail", "--silent",
                             "--connect-timeout", "18", "--max-time", "1200",
                             "--retry", "3", "--retry-all-errors", "--retry-delay", "2",
                             "--header", "@-", "--output", str(path), url],
                            env=env, input=headers.encode(), stderr=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError(f"Registry download failed (curl {result.returncode})")


def verify(path, key, size=None):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    if "sha256:" + sha.hexdigest() != key or (size is not None and path.stat().st_size != size):
        raise ValueError("Registry content digest or size mismatch")


def pack(tmp, label, manifest_digest, config_id):
    if label == "MP":
        repo = "https://ghcr.io/v2/jxxghp/moviepilot/"
        token_url = "https://ghcr.io/token?service=ghcr.io&scope=repository:jxxghp/moviepilot:pull"
    else:
        repo = "https://registry-1.docker.io/v2/library/node/"
        token_url = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/node:pull"
    part = tmp / "part"

    def token():
        download(token_url, part)
        return json.loads(part.read_bytes())["token"]

    auth = token()
    download(repo + "manifests/" + manifest_digest, part, auth, MEDIA)
    verify(part, manifest_digest)
    manifest = json.loads(part.read_bytes())
    if manifest["config"]["digest"] != config_id:
        raise ValueError("Unexpected registry configuration ID")
    layout = {"Config": config_id[7:] + ".json", "RepoTags": [], "Layers": []}
    archive = tmp / "image.tar"
    with tarfile.open(archive, "w") as tar:
        for index, entry in enumerate([manifest["config"], *manifest["layers"]]):
            key = entry["digest"]
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", key):
                raise ValueError("Malformed blob digest")
            if index:
                print(f"{label}_LAYER={index}/{len(manifest['layers'])}", flush=True)
            try:
                download(repo + "blobs/" + key, part, auth)
            except RuntimeError:
                auth = token()
                download(repo + "blobs/" + key, part, auth)
            verify(part, key, entry["size"])
            if index:
                name = f"layer-{index}/layer.tar"
                layout["Layers"].append(name)
            else:
                config = json.loads(part.read_bytes())
                if config["os"] != "linux" or config["architecture"] != "amd64":
                    raise ValueError("Unexpected platform")
                name = layout["Config"]
            tar.add(part, name, recursive=False)
        info = tarfile.TarInfo("manifest.json")
        raw = json.dumps([layout]).encode()
        info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))
    part.unlink()
    return archive


def ensure(label, manifest_digest, config_id, alias):
    result = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", config_id],
                            capture_output=True, text=True)
    if result.returncode:
        print(label + "_PROXY_DOWNLOAD=START", flush=True)
        with tempfile.TemporaryDirectory() as temp:
            archive = pack(Path(temp), label, manifest_digest, config_id)
            subprocess.run(["docker", "load", "--input", str(archive)], check=True, stdout=subprocess.DEVNULL)
    else:
        print(label + "_IMAGE_CACHE=HIT", flush=True)
    subprocess.run(["docker", "tag", config_id, alias], check=True)
    actual = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", alias], text=True)
    if actual.strip() != config_id:
        raise ValueError("Docker image ID mismatch")
    print(label + "_IMAGE_ID=VERIFIED", flush=True)


def prepare(lock):
    ensure("MP", lock["image"].split("@")[1], lock["id"], local_base(lock))
    ensure("NODE", NODE_MANIFEST, NODE_ID, NODE_LOCAL)
