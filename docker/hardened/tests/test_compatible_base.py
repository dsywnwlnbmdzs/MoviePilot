import os
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


@pytest.fixture
def repo(tmp_path):
    p = tmp_path / 'repo'
    p.mkdir()
    git(p, 'init', '-q')
    git(p, 'config', 'user.name', 'Test')
    git(p, 'config', 'user.email', 'test@example.invalid')
    (p / 'app.py').write_text('original\n')
    (p / 'docker/hardened').mkdir(parents=True)
    (p / 'docker/hardened/build.sh').write_text('old pin\n')
    git(p, 'add', '.')
    git(p, 'commit', '-qm', 'base')
    built = git(p, 'rev-parse', 'HEAD')
    (p / 'docker/hardened/build.sh').write_text('new pin\n')
    (p / 'docker/hardened/build_base.sh').write_text('host helper\n')
    (p / 'docker/hardened/deployment_check.py').write_text('host readiness probe\n')
    (p / 'docker/hardened/lan_binding.py').write_text('host bind persistence\n')
    (p / 'docker/hardened/compose.yaml').write_text('host deployment config\n')
    git(p, 'add', '.')
    git(p, 'commit', '-qm', 'host-only update')
    return p, built


def invoke(repo, tmp_path, *, changed=False, wrong_pin=False, require=True, resume=False):
    p, built = repo
    if changed:
        (p / 'app.py').write_text('new runtime\n')
        git(p, 'commit', '-qam', 'runtime change')
    head = git(p, 'rev-parse', 'HEAD')
    pin = 'other' if wrong_pin else 'resources'
    env = {**os.environ, 'TEST_LOG': str(tmp_path/'calls'), 'BASE': f'v1:{built}:{pin}:v3.3.3:sha:standard:local-media',
           'REVISION': head, 'PLUGIN': 'b'*40, 'REQUIRE': str(require).lower(), 'RESUME': str(resume).lower()}
    script = '''set -eu
source "$1/resume_candidate.sh"
source "$1/build_base.sh"
root="$2"
head="$(git -C "$root" rev-parse HEAD)"
resources_commit=resources
frontend_version=v3.3.3
frontend_sha=sha
plugin_commit="$PLUGIN"
require_cached_base="$REQUIRE"
prune_build_cache=false
work=/fixture
build_proxy_args=()
candidate=moviepilot-local:media-candidate
docker() {
    printf '%s\\n' "$*" >> "$TEST_LOG"
    if [ "$1 $2" = 'image inspect' ]; then
        case "$4" in
            '{{.Id}}') printf 'sha256:%064d\\n' 0;;
            *org.opencontainers.image.revision*) echo "$REVISION";;
            *org.moviepilot.cloudsubscribe.revision*) echo "$PLUGIN";;
            *org.moviepilot.base.inputs*) echo "$BASE";;
            *) return 1;;
        esac
    fi
}
if "$RESUME"; then select_existing_candidate; else build_local_base; fi
'''
    r = subprocess.run(['bash', '-c', script, 'test', str(HERE), str(p)], env=env, text=True, capture_output=True)
    return r, (tmp_path/'calls').read_text().splitlines()


def test_host_only_reuses_older_base(repo, tmp_path):
    r, calls = invoke(repo, tmp_path)
    assert r.returncode == 0, r.stderr
    assert 'BASE_IMAGE_CACHE=HIT' in r.stdout
    assert not any(c.startswith('build ') for c in calls)


@pytest.mark.parametrize('fault', ['changed', 'wrong_pin'])
def test_requires_cached_base_fails_without_rebuild(repo, tmp_path, fault):
    r, calls = invoke(repo, tmp_path, **{fault: True})
    assert r.returncode != 0
    assert 'refusing full rebuild' in r.stderr
    assert not any(c.startswith('build ') for c in calls)


def test_full_build_still_possible_when_requested(repo, tmp_path):
    r, calls = invoke(repo, tmp_path, changed=True, require=False)
    assert r.returncode == 0
    assert any(c.startswith('build ') for c in calls)


def test_candidate_can_have_compatible_older_base(repo, tmp_path):
    r, calls = invoke(repo, tmp_path, resume=True)
    assert r.returncode == 0, r.stderr
    assert 'CANDIDATE_REUSED=YES' in r.stdout


@pytest.mark.parametrize('fault', ['changed', 'wrong_pin'])
def test_candidate_with_incompatible_base_refused(repo, tmp_path, fault):
    r, calls = invoke(repo, tmp_path, resume=True, **{fault: True})
    assert r.returncode != 0
    assert 'CANDIDATE_REUSED' not in r.stdout

def test_overlay_compatibility_reuses_base_but_not_old_candidate(repo, tmp_path):
    p, built = repo
    (p / 'docker/hardened/patch_python_warnings.py').write_text('overlay repair\n')
    git(p, 'add', '.')
    git(p, 'commit', '-qm', 'overlay dependency repair')
    r, calls = invoke(repo, tmp_path)
    assert r.returncode == 0, r.stderr
    assert 'BASE_IMAGE_CACHE=HIT' in r.stdout
    assert not any(c.startswith('build ') for c in calls)
    old = git(p, 'rev-parse', 'HEAD^')
    check = subprocess.run(['bash', '-c', 'source "$1/resume_candidate.sh"; root="$2"; runtime_compatible "$3" "$4"', 'test', str(HERE), str(p), old, git(p,'rev-parse','HEAD')])
    assert check.returncode != 0

def test_reviewed_runtime_overlay_reuses_base_not_candidate(repo, tmp_path):
    p, _ = repo
    target = p / 'app/adapters/system/plugin/health.py'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('reviewed overlay change\\n')
    git(p, 'add', '.')
    git(p, 'commit', '-qm', 'reviewed runtime overlay')
    r, calls = invoke(repo, tmp_path)
    assert r.returncode == 0, r.stderr
    assert 'BASE_IMAGE_CACHE=HIT' in r.stdout
    assert not any(c.startswith('build ') for c in calls)
    old = git(p, 'rev-parse', 'HEAD^')
    check = subprocess.run(
        ['bash', '-c', 'source "$1/resume_candidate.sh"; root="$2"; runtime_compatible "$3" "$4"',
         'test', str(HERE), str(p), old, git(p, 'rev-parse', 'HEAD')])
    assert check.returncode != 0


def test_unreviewed_runtime_change_refuses_cached_base(repo, tmp_path):
    p, _ = repo
    target = p / 'app/other_runtime.py'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('unreviewed runtime change\\n')
    git(p, 'add', '.')
    git(p, 'commit', '-qm', 'unreviewed runtime change')
    r, calls = invoke(repo, tmp_path)
    assert r.returncode != 0
    assert 'refusing full rebuild' in r.stderr
    assert not any(c.startswith('build ') for c in calls)
