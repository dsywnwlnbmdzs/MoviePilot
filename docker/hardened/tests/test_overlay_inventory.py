"""Static contract: every cached-base runtime exception must be installed and verified."""
from pathlib import Path
import ast
import re

ROOT = Path(__file__).resolve().parents[3]
HARDENED = ROOT / "docker/hardened"


def _paths(source):
    match = re.search(r'paths=(\[[^\]]+\])', source)
    assert match, "Missing explicit overlay verification list"
    return ast.literal_eval(match.group(1))


def test_overlay_inventory_is_identical_in_build_and_runtime_checks():
    resume = (HARDENED / "resume_candidate.sh").read_text()
    dockerfile = (HARDENED / "Dockerfile").read_text()
    match = re.search(r'ai_overlay_paths=\(([^)]+)\)', resume)
    assert match
    inventory = match.group(1).split()
    assert len(inventory) == len(set(inventory)) == 20
    assert inventory == _paths(dockerfile) == _paths(resume)
    for path in inventory:
        assert path.startswith("app/") and path.endswith(".py")
        assert (ROOT / path).is_file()
        assert f"':(exclude){path}'" in resume


def test_candidate_checks_remain_strict_and_do_not_relabel_old_image():
    resume = (HARDENED / "resume_candidate.sh").read_text()
    build = (HARDENED / "build.sh").read_text()
    assert 'runtime_compatible "$revision" "$head"' in resume
    assert '"$plugin" = "$plugin_commit"' in resume
    assert "CANDIDATE_SMOKE_COMPATIBLE" not in resume
    assert 'CACHED_BASE_PREFLIGHT=INCOMPATIBLE' in build
    assert 'docker build --platform linux/amd64' in build
    assert 'verify-candidate "$candidate" "$plugin_commit" "$plugin_version"' in build
