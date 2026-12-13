import os
from pathlib import Path
import subprocess

import pytest

HELPER = Path(__file__).resolve().parents[1] / 'build_base.sh'
KEY = 'v1:head:resources:v3.3.3:sha:standard:local-media'


def run(tmp_path, *, existing='', prune=False, fail=False):
    log = tmp_path/'calls'
    env = {**os.environ, 'EXISTING': existing, 'FAIL_BUILD': str(int(fail)), 'LOG': str(log)}
    script = '''set -eu
source "$1"
head=head
resources_commit=resources
frontend_version=v3.3.3
frontend_sha=sha
work=/fixture
build_proxy_args=(--build-arg https_proxy)
prune_build_cache="$2"
docker() {
    printf '%s\\n' "$*" >> "$LOG"
    if [ "$1 $2" = 'image inspect' ]; then printf '%s\\n' "$EXISTING"; fi
    if [ "$1" = build ] && [ "$FAIL_BUILD" = 1 ]; then return 1; fi
}
build_local_base
'''
    result = subprocess.run(['bash', '-c', script, 'test', str(HELPER), str(prune).lower()], env=env, text=True, capture_output=True)
    return result, log.read_text().splitlines()


def test_base_build_labels_exact_inputs(tmp_path):
    r, calls = run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert 'BASE_IMAGE_BUILD=OK' in r.stdout
    assert any('org.moviepilot.base.inputs='+KEY in c and c.startswith('build ') for c in calls)
    assert any('--build-arg https_proxy' in c for c in calls)
    assert not any('prune' in c for c in calls)


def test_matching_base_reused(tmp_path):
    r, calls = run(tmp_path, existing=KEY)
    assert r.returncode == 0
    assert 'BASE_IMAGE_CACHE=HIT' in r.stdout
    assert not any(c.startswith('build ') for c in calls)


@pytest.mark.parametrize('existing', ['different', KEY.replace('resources', 'old-resources'), KEY.replace('head', 'old-head')])
def test_different_base_not_reused(tmp_path, existing):
    r, calls = run(tmp_path, existing=existing)
    assert r.returncode == 0
    assert any(c.startswith('build ') for c in calls)


def test_prune_after_success_only(tmp_path):
    r, calls = run(tmp_path, prune=True)
    assert r.returncode == 0
    assert calls[-2:] == ['builder prune -af', 'image prune -f']
    assert calls[1].startswith('build ')


def test_failed_base_never_prunes(tmp_path):
    r, calls = run(tmp_path, prune=True, fail=True)
    assert r.returncode != 0
    assert not any('prune' in c for c in calls)


def test_existing_base_can_prune_without_rebuilding(tmp_path):
    r, calls = run(tmp_path, existing=KEY, prune=True)
    assert r.returncode == 0
    assert calls[-2:] == ['builder prune -af', 'image prune -f']
    assert not any(c.startswith('build ') for c in calls)
