import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("proxy_images", HERE / "proxy_images.py")
images = importlib.util.module_from_spec(spec)
spec.loader.exec_module(images)


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def test_proxy_no_bypass_or_credentials_in_arguments(monkeypatch, tmp_path):
    monkeypatch.setenv("https_proxy", "http://proxy.invalid:7890")
    monkeypatch.setenv("NO_PROXY", "*")
    def curl(args, env, input, **kwargs):
        assert env["no_proxy"] == env["NO_PROXY"] == ""
        assert env["HTTPS_PROXY"] == env["https_proxy"] == "http://proxy.invalid:7890"
        assert not any("sample-secret" in arg or "proxy.invalid" in arg for arg in args)
        assert b"Bearer sample-secret" in input
        assert args[args.index("--noproxy") + 1] == ""
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(subprocess, "run", curl)
    images.download("https://example.test", tmp_path / "out", "sample-secret")
    monkeypatch.delenv("https_proxy")
    with pytest.raises(ValueError):
        images.download("https://example.test", tmp_path / "out")


@pytest.mark.parametrize("corrupt", [False, True])
def test_verified_docker_archive(monkeypatch, tmp_path, corrupt):
    config = b'{"os":"linux","architecture":"amd64"}'
    layer = b"test content"
    def entry(raw):
        return dict(size=len(raw), digest=digest(raw))
    manifest = json.dumps(dict(config=entry(config), layers=[entry(layer)])).encode()
    def fixture(url, path, bearer="", accept=""):
        if "/token?" in url:
            path.write_bytes(b'{"token":"fixture"}')
        else:
            assert bearer == "fixture"
            path.write_bytes({digest(manifest): manifest, digest(config): config,
                              digest(layer): b"damaged" if corrupt else layer}[url.split("/")[-1]])
    monkeypatch.setattr(images, "download", fixture)
    if corrupt:
        with pytest.raises(ValueError, match="digest"):
            images.pack(tmp_path, "MP", digest(manifest), digest(config))
        return
    with tarfile.open(images.pack(tmp_path, "MP", digest(manifest), digest(config))) as tar:
        item, = json.load(tar.extractfile("manifest.json"))
        assert item["RepoTags"] == []
        assert tar.extractfile(item["Config"]).read() == config
        assert tar.extractfile(item["Layers"][0]).read() == layer


def test_failure_never_falls_back_to_daemon_pull(monkeypatch):
    calls = []
    def invoke(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1)
    def fail(*args):
        raise RuntimeError("offline")
    monkeypatch.setattr(subprocess, "run", invoke)
    monkeypatch.setattr(images, "pack", fail)
    with pytest.raises(RuntimeError):
        images.ensure("MP", "manifest", "id", "alias")
    assert len(calls) == 1 and calls[0][:3] == ["docker", "image", "inspect"]


@pytest.mark.parametrize("cached", [True, False])
def test_import_only_verified_id(monkeypatch, cached):
    calls = []
    def invoke(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=int(not cached and args[1] == "image"))
    def pack(tmp, label, digest, config):
        assert (label, digest, config) == ("MP", "manifest", "config")
        target = tmp / "image.tar"
        target.write_bytes(b"fixture")
        return target
    monkeypatch.setattr(images, "pack", pack)
    monkeypatch.setattr(subprocess, "run", invoke)
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: "config\n")
    images.ensure("MP", "manifest", "config", "preview")
    assert [c[1] for c in calls] == (["image", "tag"] if cached else ["image", "load", "tag"])
    assert calls[-1] == ["docker", "tag", "config", "preview"]
    if not cached:
        assert not Path(calls[1][-1]).exists()


def test_proxy_build_uses_local_images_without_registry_frontend():
    lock = json.loads((HERE / "official.json").read_text())
    assert images.local_base(lock).startswith("moviepilot-local:official-")
    assert "# syntax=" not in (HERE / "Dockerfile.official").read_text()
    build = (HERE / "build.sh").read_text()
    assert "node_image=" + images.NODE_LOCAL in build
    assert "node_options=(--pull=never)" in build
