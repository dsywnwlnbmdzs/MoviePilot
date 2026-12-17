"""Offline official-image adapter checks. No daemon or real service state required."""
import copy
import importlib.util
import json
from pathlib import Path
import re
import stat
import subprocess
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("official", HERE / "prepare_official.py")
official = importlib.util.module_from_spec(spec)
spec.loader.exec_module(official)
LOCK = json.loads((HERE / "official.json").read_text())


def test_reviewed_inputs(tmp_path):
    paths = re.search(r"ai_overlay_paths=\(([^)]+)\)", (HERE / "resume_candidate.sh").read_text())[1].split()
    assert len(paths) == 20
    assert re.fullmatch(r"ghcr.io/jxxghp/moviepilot@sha256:[0-9a-f]{64}", LOCK["image"])
    official.stage(tmp_path, LOCK, paths)
    recipe = (tmp_path / "Dockerfile").read_text()
    assert recipe.count("FROM ") == 1
    assert "COPY ai-overlay/" not in recipe
    assert "seal-permissions /opt/venv" in recipe
    assert recipe.endswith((HERE / "Dockerfile").read_text().split("COPY bundle/")[1])
    assert (tmp_path / "official/entrypoint.sh").read_bytes() == (HERE.parent / "entrypoint.sh").read_bytes()
    with pytest.raises(ValueError):
        official.stage(tmp_path, LOCK, paths[:-1])


def test_image_pins_and_cache(monkeypatch):
    image = dict(Id=LOCK["id"], Os="linux", Architecture="amd64",
                 Config=dict(Entrypoint=["/usr/bin/tini", "-g", "--", "/entrypoint.sh"],
                             WorkingDir="/app", Labels=dict(LOCK["labels"])))
    calls = []
    monkeypatch.setattr(official, "check_checkout", lambda *a: None)
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(subprocess, "check_output", lambda args: json.dumps([image]))
    args = (LOCK, "v3.3.6", LOCK["labels"]["org.moviepilot.frontend-digest"][7:], "root", "head")
    official.preflight(*args)
    assert calls == [["docker", "image", "inspect", LOCK["image"]]]
    for key in ("Id", "Os", "Architecture"):
        with pytest.raises(ValueError):
            official.check_image(dict(image, **{key: "wrong"}), LOCK)
    image["Config"]["Labels"]["org.moviepilot.frontend-digest"] = "wrong"
    with pytest.raises(ValueError):
        official.preflight(*args)


def test_uncovered_runtime_changes_stop(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-C", tmp_path, *args], text=True).strip()
    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("commit", "--allow-empty", "-qm", "source")
    lock = copy.deepcopy(LOCK)
    lock["labels"]["org.moviepilot.source-revision"] = git("rev-parse", "HEAD")
    for path in ("app/runtime/hardened.py", "app/unknown.py"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("# new")
        git("add", path)
        git("commit", "-qm", path)
        if path == "app/runtime/hardened.py":
            official.check_checkout(lock, tmp_path, "HEAD")
        else:
            with pytest.raises(subprocess.CalledProcessError):
                official.check_checkout(lock, tmp_path, "HEAD")


@pytest.fixture
def layout(tmp_path):
    root, overlay, control = (tmp_path / n for n in ("root", "overlay", "control"))
    control.mkdir()
    lock = copy.deepcopy(LOCK)
    for name, value in lock["original"].items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if value is not None:
            path.write_bytes(b"# upstream")
            lock["original"][name] = official.digest(path.read_bytes())
    for path in lock["paths"]:
        target = overlay / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"# reviewed")
    for name in official.SCRIPTS:
        (control / name).write_bytes(b"# control")
    (root / "app/app/plugins/extra").mkdir()
    return root, overlay, control, lock, [official.digest(b"# reviewed")] * len(lock["paths"])


def test_isolated_apply(layout):
    official.apply(*layout)
    root, _, _, lock, _ = layout
    assert all((root / "app" / name).read_bytes() == b"# reviewed" for name in lock["paths"])
    assert (root / "entrypoint.sh").read_bytes() == b"# upstream"
    for name in official.SCRIPTS:
        target = root / official.CONTROL / name
        assert target.read_bytes() == (root / "app/docker" / name).read_bytes() == b"# control"
        assert stat.S_IMODE(target.stat().st_mode) == 0o500
    assert sorted(p.name for p in (root / "app/app/plugins").iterdir()) == ["__init__.py"]


@pytest.mark.parametrize("fault", ["file", "new", "symlink", "digest", "syntax"])
def test_mismatch_stops_before_writes(layout, fault):
    root, overlay, _, lock, hashes = layout
    if fault == "file":
        (root / "app/uv.lock").write_bytes(b"changed")
    elif fault == "new":
        (root / "app/app/runtime/hardened.py").touch()
    elif fault == "symlink":
        (root / "app/app/runtime/hardened.py").symlink_to(root / "absent")
    elif fault == "digest":
        hashes[-1] = "bad"
    else:
        (overlay / lock["paths"][-1]).write_bytes(b"def (")
        hashes[-1] = official.digest(b"def (")
    with pytest.raises((ValueError, SyntaxError)):
        official.apply(*layout)
    assert (root / "app/app/plugins/extra").is_dir()
    assert (root / "app" / lock["paths"][0]).read_bytes() == b"# upstream"


@pytest.mark.parametrize("arg", ["--start", "--prune-build-cache", "--resume-candidate", "--require-cached-base"])
def test_no_live_changes(arg):
    rc = subprocess.run(["bash", HERE / "update.sh", "--official", arg], capture_output=True)
    assert rc.returncode == 2 and b"Official preview" in rc.stderr
