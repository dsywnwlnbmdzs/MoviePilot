"""Download Linux amd64 images through a per-command proxy, without changing dockerd."""
import base64
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

NODE_MANIFEST = "sha256:1471ea646673136b8308550ac14b36d847ffb21c24bc31828279e443c924e488"
NODE_ID = "sha256:63f353576d0e76c02b332bae8d4ed04b7a99bd6645904072043c117986ef5e7c"
NODE_LOCAL = "moviepilot-local:node-22.16.0-63f353576d0e"
MEDIA = "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
OWNER = "dsywnwlnbmdzs"
REPO = OWNER + "/moviepilot-runtime"
TOKEN = Path("/etc/mp-media/ghcr-read-token")


def download(url, path, auth="", accept="*/*"):
    proxy = os.environ.get("https_proxy")
    if not proxy:
        raise ValueError("Missing proxy")
    env = dict(os.environ, https_proxy=proxy, HTTPS_PROXY=proxy, NO_PROXY="", no_proxy="")
    headers = "Accept: " + accept + "\n"
    if auth:
        if not re.fullmatch(r"(Basic|Bearer) [A-Za-z0-9._~+/=-]+", auth):
            raise ValueError("Invalid registry credentials")
        headers += "Authorization: " + auth + "\n"
    result = subprocess.run(["curl", "-q", "--proto", "=https", "--proto-redir", "=https",
                             "--location", "--noproxy", "", "--fail", "--silent",
                             "--connect-timeout", "20", "--max-time", "1200", "--retry", "3",
                             "--retry-delay", "2", "--header", "@-", "--output", str(path),
                             "--write-out", "%{http_code}", url],
                            env=env, input=headers.encode(), capture_output=True)
    if result.stdout in (b"401", b"403"):
        raise PermissionError("Registry access denied")
    if result.returncode:
        raise RuntimeError(f"Proxy download failed (curl {result.returncode})")


def verify(path, key, size=None):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    if "sha256:" + sha.hexdigest() != key or (size is not None and path.stat().st_size != size):
        raise ValueError("Registry digest or size mismatch")


def manifest(part, runtime_key):
    if runtime_key:
        if not re.fullmatch("[0-9a-f]{64}", runtime_key):
            raise ValueError("Invalid runtime key")
        repo = "https://ghcr.io/v2/" + REPO + "/"
        token_url = "https://ghcr.io/token?service=ghcr.io&scope=repository:" + REPO + ":pull"
        ref = "amd64-" + runtime_key
    else:
        repo = "https://registry-1.docker.io/v2/library/node/"
        token_url = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/node:pull"
        ref = NODE_MANIFEST

    def request(secret):
        basic = "Basic " + base64.b64encode((OWNER + ":" + secret).encode()).decode() if secret else ""
        download(token_url, part, basic)
        auth = "Bearer " + json.loads(part.read_bytes())["token"]
        download(repo + "manifests/" + ref, part, auth, MEDIA)
        if not runtime_key:
            verify(part, NODE_MANIFEST)
        return auth, json.loads(part.read_bytes())

    try:
        auth, data = request(TOKEN.read_text().strip() if runtime_key and TOKEN.exists() else "")
    except PermissionError:
        if not runtime_key or TOKEN.exists() or os.geteuid() != 0 or not sys.stdin.isatty():
            raise
        secret = getpass.getpass("GHCR private. Enter read:packages PAT (saved root-only in /etc/mp-media): ")
        if not secret:
            raise PermissionError("Empty token")
        auth, data = request(secret)
        TOKEN.parent.mkdir(mode=0o700, exist_ok=True)
        with os.fdopen(os.open(TOKEN, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as handle:
            handle.write(secret)
    return repo, auth, data


def check_config(config, runtime_key):
    if config["os"] != "linux" or config["architecture"] != "amd64":
        raise ValueError("Unexpected platform")
    if runtime_key and config["config"]["Labels"].get("org.moviepilot.runtime.key") != runtime_key:
        raise ValueError("Wrong runtime key")


def load_image(tmp, runtime_key):
    part = tmp / "part"
    repo, auth, data = manifest(part, runtime_key)
    image_id = data["config"]["digest"]
    if not runtime_key and image_id != NODE_ID:
        raise ValueError("Wrong Node image")
    entries = [data["config"], *data["layers"]]
    if not entries[1:] or any(not re.fullmatch("sha256:[a-f0-9]{64}", e["digest"]) for e in entries):
        raise ValueError("Malformed manifest")
    layout = {"Config": image_id[7:] + ".json", "RepoTags": [], "Layers": []}
    archive = tmp / "image.tar"
    with tarfile.open(archive, "w") as tar:
        for index, entry in enumerate(entries):
            key = entry["digest"]
            if index:
                print(f"PROXY_LAYER={index}/{len(entries)-1}", flush=True)
            try:
                download(repo + "blobs/" + key, part, auth)
            except PermissionError:
                repo, auth, fresh = manifest(part, runtime_key)
                if data != fresh:
                    raise ValueError("Image changed during download")
                download(repo + "blobs/" + key, part, auth)
            verify(part, key, entry["size"])
            if index:
                name = f"layer-{index}/layer.tar"
                layout["Layers"].append(name)
            else:
                check_config(json.loads(part.read_bytes()), runtime_key)
                name = layout["Config"]
            tar.add(part, name, recursive=False)
            part.unlink()
        info = tarfile.TarInfo("manifest.json")
        raw = json.dumps([layout]).encode()
        info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))
    subprocess.run(["docker", "load", "--input", str(archive)], check=True, stdout=subprocess.DEVNULL)
    return image_id


def main(args):
    if args == ["node"]:
        runtime_key, alias = None, NODE_LOCAL
    elif len(args) == 2 and args[0] == "runtime":
        runtime_key, alias = args[1], "moviepilot-local:runtime"
    else:
        raise ValueError("Bad image selection")
    if not runtime_key and subprocess.run(["docker", "image", "inspect", NODE_ID], capture_output=True).returncode == 0:
        image_id = NODE_ID
        print("NODE_CACHE=HIT")
    else:
        print("PROXY_DOWNLOAD=" + args[0], flush=True)
        with tempfile.TemporaryDirectory() as temp:
            docker_root = subprocess.check_output(["docker", "info", "--format", "{{.DockerRootDir}}"], text=True).strip()
            if shutil.disk_usage(docker_root).free < (5 if runtime_key else 1) * 1024**3:
                raise RuntimeError("Not enough free Docker storage for import")
            image_id = load_image(Path(temp), runtime_key)
    subprocess.run(["docker", "tag", image_id, alias], check=True)
    print("VERIFIED_IMAGE=" + image_id)


if __name__ == "__main__":
    main(sys.argv[1:])
