"""Build-only adapter for a reviewed Linux amd64 MoviePilot release."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
CONTROL = "usr/local/lib/moviepilot/control"
SCRIPTS = ("entrypoint.sh", "update.sh")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_image(image, lock):
    require(image["Id"] == lock["id"] and image["Os"] == "linux" and image["Architecture"] == "amd64",
            "Unexpected official image ID or platform")
    config = image["Config"]
    require(config["Entrypoint"] == ["/usr/bin/tini", "-g", "--", "/entrypoint.sh"]
            and config["WorkingDir"] == "/app", "Official launcher changed")
    for key, value in lock["labels"].items():
        require(config["Labels"].get(key) == value, "Unexpected image label " + key)


def check_checkout(lock, root, head):
    upstream = lock["labels"]["org.moviepilot.source-revision"]
    git = ["git", "-C", root]
    subprocess.run([*git, "merge-base", "--is-ancestor", upstream, head], check=True)
    excluded = [":(exclude)" + name for name in lock["paths"]]
    # The official build replaces our custom Dockerfile. All other changes to
    # application and container inputs must be covered by the reviewed adapter.
    subprocess.run([*git, "diff", "--quiet", upstream, head, "--",
                    "app", "docker", "version.py", "pyproject.toml", "uv.lock",
                    ":(exclude)docker/hardened/**", ":(exclude)docker/Dockerfile",
                    ":(exclude)docker/entrypoint.sh", ":(exclude)docker/update.sh", *excluded],
                   check=True)


def preflight(lock, version, frontend_sha, root, head):
    check_checkout(lock, root, head)
    require("v" + lock["labels"]["org.opencontainers.image.version"] == version and
            lock["labels"]["org.moviepilot.frontend-digest"] == "sha256:" + frontend_sha,
            "Frontend pin is incompatible with the official image")
    proxied = os.environ.get("MP_OFFICIAL_PROXY_PULL") == "1"
    ref = lock["image"]
    if proxied:
        import proxy_images
        proxy_images.prepare(lock)
        ref = proxy_images.local_base(lock)
    inspect = ["docker", "image", "inspect", ref]
    if subprocess.run(inspect, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        require(not proxied, "Imported image missing, direct pull disabled")
        subprocess.run(["docker", "pull", "--platform", "linux/amd64", ref], check=True)
    image, = json.loads(subprocess.check_output(inspect))
    check_image(image, lock)
    print("OFFICIAL_BASE=VERIFIED", flush=True)


def stage(context, lock, paths):
    require(paths == lock["paths"], "Overlay inventory must be reviewed again")
    for name in ("version.py", "pyproject.toml", "uv.lock"):
        require(digest((HERE.parents[1] / name).read_bytes()) == lock["original"]["app/" + name],
                "Official base input changed: " + name)
    dest = context / "official"
    dest.mkdir()
    for path in (HERE / "official.json", HERE / "prepare_official.py", *(HERE.parent / f for f in SCRIPTS)):
        shutil.copyfile(path, dest / path.name)
    # Both build paths use the exact same CloudSubscribe, dependency and browser steps.
    marker = "COPY bundle/ /opt/moviepilot-plugins/\n"
    shared = (HERE / "Dockerfile").read_text()
    require(shared.count(marker) == 1, "Missing shared plugin stage")
    header = (HERE / "Dockerfile.official").read_text()
    (context / "Dockerfile").write_text(header + "\n" + marker + shared.split(marker)[1])


def apply(root, overlay, controls, lock, hashes):
    """Validate the full release and all replacements before writing anything."""
    for name, expected in lock["original"].items():
        path = root / name
        require(path.resolve() == path and not path.is_symlink(), "Unsafe target " + name)
        if expected is None:
            require(not path.exists(), "Unexpected existing file " + name)
        else:
            require(path.is_file() and digest(path.read_bytes()) == expected, "Release mismatch: " + name)
    paths = lock["paths"]
    require(len(paths) == len(hashes) and len(set(paths)) == len(paths), "Invalid overlay inventory")
    changes = []
    for name, expected in zip(paths, hashes):
        rel = "app/" + name
        require(rel in lock["original"] and name.startswith("app/") and name.endswith(".py"),
                "Unreviewed overlay path")
        data = (overlay / name).read_bytes()
        require(digest(data) == expected, "Overlay hash mismatch: " + name)
        compile(data, name, "exec")
        changes.append((root / rel, data, 0o644))
    for name in SCRIPTS:
        data = (controls / name).read_bytes()
        for prefix, mode in ((CONTROL, 0o500), ("app/docker", 0o644)):
            changes.append((root / prefix / name, data, mode))
    plugins = root / "app/app/plugins"
    # Keep only the original Python package initializer. The local bundle is installed later.
    for path in plugins.iterdir():
        if path.name != "__init__.py":
            if path.is_symlink() or not path.is_dir():
                path.unlink()
            else:
                shutil.rmtree(path)
    for path, data, mode in changes:
        path.write_bytes(data)
        path.chmod(mode)
    print("OFFICIAL_OVERLAY=VERIFIED", flush=True)


if __name__ == "__main__":
    plan = json.loads((HERE / "official.json").read_text())
    cmd, *args = sys.argv[1:]
    if cmd == "preflight":
        preflight(plan, *args)
    elif cmd == "stage":
        stage(Path(args[0]), plan, args[1:])
        if os.environ.get("MP_OFFICIAL_PROXY_PULL") == "1":
            import proxy_images
            print(proxy_images.local_base(plan))
        else:
            print(plan["image"])
    elif cmd == "apply":
        apply(Path("/"), Path("/tmp/overlay"), HERE, plan, args[0].split(":"))
    else:
        raise SystemExit("Unknown operation")
