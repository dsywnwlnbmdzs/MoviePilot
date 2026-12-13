import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from prepare_bundle import assemble


def cmd(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()


@pytest.fixture
def source(tmp_path):
    repo = tmp_path / "repo"; repo.mkdir()
    cmd(repo, "init", "-q")
    cmd(repo, "config", "user.name", "Fixture")
    cmd(repo, "config", "user.email", "fixture@example.test")
    plugin = repo / "plugins.v2/cloudsubscribe"; plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text('class CloudSubscribe:\n    plugin_version = "1.7.14"\n')
    (plugin / "requirements.txt").write_text("numpy>=2\n")
    other = repo / "plugins.v2/other"; other.mkdir()
    (other / "__init__.py").write_text("pass\n")
    (repo / "package.v2.json").write_text(json.dumps({"CloudSubscribe": {"version": "1.7.14", "release": True, "icon": "https://example.test/icon.png"}, "Other": {"version": "9"}}))
    cmd(repo, "add", "."); cmd(repo, "commit", "-qm", "fixture")
    commit = cmd(repo, "rev-parse", "HEAD")
    dist = tmp_path / "dist"; (dist / "assets").mkdir(parents=True)
    (dist / "assets/remoteEntry.js").write_text("export default {};\n")
    return repo, commit, dist, tmp_path / "bundle"


def test_pinned_only_plugin_and_manifest(source):
    repo, commit, dist, output = source
    # The bundle reads exact committed bytes, not mutable working-tree source.
    (repo / "plugins.v2/cloudsubscribe/__init__.py").write_text("unreviewed = True\n")
    assemble(repo, commit, dist, output)
    index = json.loads((output / "package.v2.json").read_text())
    assert list(index) == ["CloudSubscribe"]
    assert not index["CloudSubscribe"]["release"] and not index["CloudSubscribe"]["icon"]
    assert not (output / "plugins.v2/other").exists()
    assert "1.7.14" in (output / "plugins.v2/cloudsubscribe/__init__.py").read_text()
    manifest = json.loads((output / "bundle-manifest.json").read_text())
    assert manifest["plugin_commit"] == commit
    for name, digest in manifest["sha256"].items():
        assert hashlib.sha256((output / name).read_bytes()).hexdigest() == digest
    assert (output / "plugins.v2/cloudsubscribe/dist/assets/remoteEntry.js").is_file()


def test_no_overwrite(source):
    assemble(*source)
    with pytest.raises(ValueError):
        assemble(*source)


def test_reject_floating_ref(source):
    repo, _, dist, output = source
    with pytest.raises(ValueError):
        assemble(repo, "HEAD", dist, output)
    assert not output.exists()


def test_missing_ui_and_symlink_fail(source):
    repo, commit, dist, output = source
    p = dist / "assets/remoteEntry.js"
    p.unlink()
    with pytest.raises(ValueError):
        assemble(repo, commit, dist, output)
    p.symlink_to(repo / "package.v2.json")
    with pytest.raises(ValueError):
        assemble(repo, commit, dist, output)
    assert not output.exists()


def test_git_symlink_fail(source):
    repo, _, dist, output = source
    (repo / "plugins.v2/cloudsubscribe/leak").symlink_to("../../package.v2.json")
    cmd(repo, "add", "."); cmd(repo, "commit", "-qm", "bad")
    with pytest.raises(ValueError):
        assemble(repo, cmd(repo, "rev-parse", "HEAD"), dist, output)
    assert not output.exists()


def test_version_mismatch(source):
    repo, _, dist, output = source
    (repo / "plugins.v2/cloudsubscribe/__init__.py").write_text('plugin_version = "99"\n')
    cmd(repo, "add", "."); cmd(repo, "commit", "-qm", "bad")
    with pytest.raises(ValueError):
        assemble(repo, cmd(repo, "rev-parse", "HEAD"), dist, output)
    assert not output.exists()
