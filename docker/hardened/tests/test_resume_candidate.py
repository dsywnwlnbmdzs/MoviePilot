import os
from pathlib import Path
import subprocess

import pytest

HELPER = Path(__file__).resolve().parents[1] / 'resume_candidate.sh'
IMAGE = 'sha256:' + 'a'*64
PLUGIN = 'b'*40


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


@pytest.fixture
def source(tmp_path):
    repo = tmp_path/'repo'
    repo.mkdir()
    git(repo, 'init', '-q')
    git(repo, 'config', 'user.name', 'Fixture')
    git(repo, 'config', 'user.email', 'fixture@example.invalid')
    (repo/'app.py').write_text('reviewed runtime\n')
    (repo/'docker/hardened').mkdir(parents=True)
    (repo/'docker/hardened/build.sh').write_text('old smoke\n')
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'image input')
    revision = git(repo, 'rev-parse', 'HEAD')
    (repo/'docker/hardened/build.sh').write_text('new smoke\n')
    git(repo, 'commit', '-qam', 'host-only fix')
    return repo, revision


def run(source, tmp_path, *, image=IMAGE, plugin=PLUGIN, revision=None, base_inputs=None, fail_smoke=False):
    repo, built = source
    revision = built if revision is None else revision
    base_inputs = f'v1:{revision}:resources:v3.3.3:frontend:standard:local-media' if base_inputs is None else base_inputs
    log = tmp_path/'docker.log'
    env = {**os.environ, 'TEST_IMAGE': image, 'TEST_REVISION': revision, 'TEST_PLUGIN': plugin,
           'TEST_BASE': base_inputs, 'TEST_LOG': str(log), 'FAIL_SMOKE': str(int(fail_smoke))}
    script = '''set -eu
source "$1"
root="$2"
head="$(git -C "$root" rev-parse HEAD)"
plugin_commit="$3"
resources_commit=resources
frontend_version=v3.3.3
frontend_sha=frontend
candidate=moviepilot-local:media-candidate
docker() {
    printf '%s\\n' "$*" >> "$TEST_LOG"
    if [ "$1 $2" = 'image inspect' ]; then
        case "$4" in
            '{{.Id}}') echo "$TEST_IMAGE";;
            *org.opencontainers.image.revision*) echo "$TEST_REVISION";;
            *org.moviepilot.cloudsubscribe.revision*) echo "$TEST_PLUGIN";;
            *org.moviepilot.base.inputs*) echo "$TEST_BASE";;
            *) return 1;;
        esac
    elif [ "$1" = run ]; then
        [ "$FAIL_SMOKE" = 0 ]
    fi
}
select_existing_candidate
check_candidate_image
docker tag "$candidate" moviepilot-local:media
'''
    r = subprocess.run(['bash','-c',script,'test',str(HELPER),str(repo),PLUGIN],env=env,text=True,capture_output=True)
    return r, log.read_text().splitlines()


def test_host_only_change_reuses_exact_image(source,tmp_path):
    r,calls=run(source,tmp_path)
    assert r.returncode == 0,r.stderr
    assert 'CANDIDATE_REUSED=YES' in r.stdout
    smoke = next(c for c in calls if c.startswith('run ') and '--tmpfs' in c)
    assert '--network none --user 1000:1000' in smoke
    assert '--tmpfs /moviepilot:rw,nosuid,nodev,uid=1000,gid=1000,mode=0700' in smoke
    assert '-e HOME=/moviepilot' in smoke and IMAGE in smoke
    assert calls[-1] == f'tag {IMAGE} moviepilot-local:media'
    assert not any(c.startswith('build ') for c in calls)


@pytest.mark.parametrize('kwargs',[{'image':'invalid'},{'plugin':'c'*40},{'revision':'0'*40},{'base_inputs':'wrong'}])
def test_incompatible_candidate_stops_before_smoke(source,tmp_path,kwargs):
    r,calls=run(source,tmp_path,**kwargs)
    assert r.returncode != 0
    assert not any(c.startswith(('run ','tag ')) for c in calls)


def test_changed_runtime_requires_rebuild(source,tmp_path):
    repo,_=source
    (repo/'app.py').write_text('changed runtime\n')
    git(repo,'commit','-qam','runtime changes')
    r,calls=run(source,tmp_path)
    assert r.returncode != 0
    assert not any(c.startswith(('run ','tag ')) for c in calls)


def test_failed_smoke_never_promotes(source,tmp_path):
    r,calls=run(source,tmp_path,fail_smoke=True)
    assert r.returncode != 0
    assert not any(c.startswith('tag ') for c in calls)
