import os
import subprocess
from pathlib import Path

import pytest
from test_local_update import git, init

HERE = Path(__file__).resolve().parents[1]


@pytest.fixture
def build(tmp_path):
    from test_overlay_inventory import _paths
    overlay = _paths((HERE / "Dockerfile").read_text())
    # Use real local Git trees, with only Docker commands simulated.
    plugin = init(tmp_path/'plugin', 'main', {
        'package.v2.json': '{"CloudSubscribe":{"version":"1.7.24"}}',
        'plugins.v2/cloudsubscribe/__init__.py': 'class CloudSubscribe:\n    plugin_version = "1.7.24"\n',
        'plugins.v2/cloudsubscribe/requirements.txt': 'numpy>=2\n',
        'tests/test_cloud_routing.py': 'print("routing")',
        'tests/test_unified_cloudsubscribe.py': 'print("unified")',
        'tests/test_filemanager_sync.py': 'print("filemanager regression executed")',
        'frontend/cloudsubscribe/package.json': '{}\n',
    })
    mp = init(tmp_path/'mp', 'v3', {
        'version.py': "FRONTEND_VERSION = 'v3.3.6'\n",
        **{path: (HERE.parents[1] / path).read_text() for path in (
            "docker/hardened/tests/test_ai_policy.py",
            *overlay,
        )},
        'docker/Dockerfile': 'FROM scratch\n',
        'docker/hardened/build.sh': (HERE/'build.sh').read_text(),
        'docker/hardened/build_proxy.sh': (HERE/'build_proxy.sh').read_text(),
        'docker/hardened/build_base.sh': (HERE/'build_base.sh').read_text(),
        'docker/hardened/resume_candidate.sh': (HERE/'resume_candidate.sh').read_text(),
        'docker/hardened/prepare_bundle.py': (HERE/'prepare_bundle.py').read_text(),
        'docker/hardened/Dockerfile': 'FROM scratch\n',
        'docker/hardened/verify_build_inputs.py': 'pass\n',
        'docker/hardened/patch_python_warnings.py': (HERE/'patch_python_warnings.py').read_text(),
        'docker/hardened/prepare_browser.py': 'import pathlib,sys,os\nassert sys.argv[1]=="prefetch"\nif os.getenv("FAIL_BROWSER_PREFETCH"): sys.exit(1)\np=pathlib.Path(sys.argv[2]);p.mkdir();(p/"SHA256SUMS").write_text("fixture")\n',
        'docker/hardened/deployment_check.py': (HERE/'deployment_check.py').read_text(),
        'docker/hardened/lan_binding.py': (HERE/'lan_binding.py').read_text(),
        'docker/hardened/compose.yaml': 'services: {}\n',
    })
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    log=tmp_path/'docker.log'
    docker=bin_dir/'docker'
    docker.write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
args=sys.argv[1:]
with open(os.environ['TEST_DOCKER_LOG'],'a') as f: f.write(json.dumps(args)+'\\n')
if args[:2]==['image','inspect'] and '--format' in args and args[-1] in ('moviepilot-local:node-22.16.0-63f353576d0e', os.getenv('TEST_LOCAL_BASE')):
    print(os.environ['TEST_NODE_ID'] if 'node-' in args[-1] else os.environ['TEST_BASE_ID'])
    sys.exit(0)
if args[:2]==['image','inspect'] and (args[-1].startswith('ghcr.io/') or args[-1]==os.getenv('TEST_LOCAL_BASE')):
    print(os.environ['TEST_OFFICIAL_IMAGE'])
    sys.exit(0)
if args[0]=='compose' and 'ps' in args:
    print(args[-1]+'-fixture')
if args[:2]==['image','inspect'] and '--format' in args and args[args.index('--format')+1]=='{{.Id}}':
    print('sha256:' + ('a' if args[-1]=='moviepilot-local:media' else 'b')*64)
if 'inspect' in args and any('org.moviepilot.cloudsubscribe.revision' in a for a in args):
    print(os.environ['MP_PLUGIN_COMMIT'])
    sys.exit(0)
if '1.7.24' in args and os.environ['MP_PLUGIN_COMMIT'] in args:
    print("VERIFIED")
    sys.exit(0)
if args[0]=='inspect':
    print('running healthy')
if args[0]=='compose' and 'exec' in args:
    if 'sh' in args:
        print('OK')
    elif 'curl' in args:
        print(json.dumps({'Id':'fixture','Version':'4.9'}))
if args[0]=='run' and '--network' in args:
    sys.exit(int(os.getenv('FAIL_SMOKE','0')))
if args[0]=='run' and '-v' in args:
    # Model Vite's actual output relative to its config/work directory.
    # Anything outside the bind mount disappears with the --rm container.
    host, mount = args[args.index('-v')+1].split(':',1)
    cwd = args[args.index('-w')+1]
    output = Path(os.path.normpath(cwd+'/../../plugins.v2/cloudsubscribe/dist/assets'))
    if output.is_relative_to(mount) and not os.getenv('MISSING_FRONTEND'):
        p = Path(host)/output.relative_to(mount)
        p.mkdir(parents=True,exist_ok=True)
        (p/'remoteEntry.js').write_text('export default {};')
if args[0]=='build' and 'moviepilot-local:official-candidate' in args:
    recipe = (Path(args[-1]) / 'Dockerfile').read_text()
    assert 'prepare_official.py apply' in recipe and 'COPY bundle/' in recipe
    assert (Path(args[-1]) / 'official/entrypoint.sh').is_file()
if args[0]=='build' and 'moviepilot-local:media-candidate' in args:
    import hashlib
    inputs = [a for a in args if a.startswith("MP_AI_OVERLAY_SHA256=")][0].split("=")[1].split(":")
    paths = os.environ["TEST_OVERLAY"].split()
    assert inputs == [hashlib.sha256((Path(args[-1]) / "ai-overlay" / path).read_bytes()).hexdigest()
                      for path in paths]
    root=Path(args[-1])/'bundle/plugins.v2/cloudsubscribe'
    assert (root/'dist/assets/remoteEntry.js').read_text()=='export default {};'
    assert (root/'__init__.py').is_file()
    assert (Path(args[-1])/'browser-artifacts/SHA256SUMS').read_text()=='fixture'
''')
    docker.chmod(0o755)
    env={**os.environ,'PATH':str(bin_dir)+os.pathsep+os.environ['PATH'],
         'TEST_OVERLAY':' '.join(overlay), 'TEST_DOCKER_LOG':str(log),'MP_PLUGIN_REPO':str(plugin),
         'MP_PLUGIN_COMMIT':git(plugin,'rev-parse','HEAD'),
         'STATE_DIR':str(tmp_path/'state'),'STRM_DIR':str(tmp_path/'state/strm'),
         'LAN_BIND':'127.0.0.1'}
    return mp,env,log


def run(build,*args,fail=False):
    import json
    mp,env,log=build
    env={**env,'FAIL_SMOKE':'1' if fail else '0'}
    r=subprocess.run(['bash',str(mp/'docker/hardened/build.sh'),*args],env=env,capture_output=True,text=True)
    return r,[json.loads(line) for line in log.read_text().splitlines()]


def test_candidate_build_never_promotes(build):
    r,calls=run(build)
    assert r.returncode==0,r.stderr
    assert "filemanager regression executed" in r.stdout
    assert "MP_FILEMANAGER_OVERLAY=VERIFIED" in r.stdout
    assert any('moviepilot-local:media-candidate' in x and x[0]=='build' for x in calls)
    assert not any(x[0] in ('tag','compose') for x in calls)


@pytest.mark.skipif(os.geteuid()!=0,reason='explicit --start requires root')
def test_failed_smoke_never_promotes(build):
    r,calls=run(build,'--start',fail=True)
    assert r.returncode!=0
    assert not any(x[0] in ('tag','compose') for x in calls)


@pytest.mark.skipif(os.geteuid()!=0,reason='explicit --start requires root')
def test_promotion_happens_after_smoke(build):
    r,calls=run(build,'--start')
    assert r.returncode==0,r.stderr
    smoke=next(i for i,x in enumerate(calls) if x[0]=='run' and '--tmpfs' in x)
    previous=calls.index(['tag','moviepilot-local:media','moviepilot-local:media-previous'])
    promote=calls.index(['tag','moviepilot-local:media-candidate','moviepilot-local:media'])
    start=next(i for i,x in enumerate(calls) if x[0]=='compose' and 'up' in x)
    assert smoke<previous<promote<start


def test_missing_frontend_stops_before_image_build(build):
    _, env, _ = build
    env['MISSING_FRONTEND'] = '1'
    r,calls=run(build)
    assert r.returncode!=0
    assert 'frontend output missing' in r.stderr
    assert not any(x[0] in ('build','tag','compose') for x in calls)


def test_build_proxy_is_passed_to_both_builds_and_frontend(build):
    _, env, _ = build
    for key in list(env):
        if key.lower() in ('http_proxy', 'https_proxy', 'no_proxy', 'all_proxy'):
            env.pop(key)
    env['HTTP_PROXY'] = 'http://example.invalid:7890'
    env['HTTPS_PROXY'] = 'http://example.invalid:7890'
    r, calls = run(build)
    assert r.returncode == 0, r.stderr
    builds = [x for x in calls if x[0] == 'build']
    assert len(builds) == 2
    for call in builds:
        names = [call[i+1] for i, v in enumerate(call[:-1]) if v == '--build-arg']
        assert {'http_proxy', 'HTTP_PROXY', 'https_proxy', 'HTTPS_PROXY'} <= set(names)
    frontend = next(x for x in calls if x[0] == 'run' and '-v' in x)
    names = [frontend[i+1] for i, v in enumerate(frontend[:-1]) if v == '-e']
    assert {'http_proxy', 'HTTP_PROXY', 'https_proxy', 'HTTPS_PROXY'} <= set(names)
    assert not any('example.invalid' in arg for call in calls for arg in call)


def test_browser_prefetch_failure_stops_before_docker_build(build):
    _, env, _ = build
    env['FAIL_BROWSER_PREFETCH'] = '1'
    r,calls=run(build)
    assert r.returncode != 0
    assert not any(x[0] in ('build','run','tag','compose') for x in calls)


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("proxied", [False, True])
def test_official_preview_isolated_from_local_base_and_services(build, fail, proxied):
    import json
    mp, env, _ = build
    for path in ("version.py", "pyproject.toml", "uv.lock", "docker/entrypoint.sh", "docker/update.sh",
                 "docker/hardened/Dockerfile", "docker/hardened/Dockerfile.official",
                 "docker/hardened/prepare_official.py", "docker/hardened/proxy_images.py"):
        (mp / path).write_bytes((HERE.parents[1] / path).read_bytes())
    git(mp, "add", ".")
    git(mp, "commit", "-qm", "fixture release")
    lock = json.loads((HERE / "official.json").read_text())
    lock["labels"]["org.moviepilot.source-revision"] = git(mp, "rev-parse", "HEAD")
    (mp / "docker/hardened/official.json").write_text(json.dumps(lock))
    git(mp, "add", ".")
    git(mp, "commit", "-qm", "pin fixture release")
    env["TEST_OFFICIAL_IMAGE"] = json.dumps([dict(
        Id=lock["id"], Os="linux", Architecture="amd64",
        Config=dict(Entrypoint=["/usr/bin/tini", "-g", "--", "/entrypoint.sh"],
                    WorkingDir="/app", Labels=lock["labels"]))])
    env.pop("MP_BUILD_PROXY", None)
    if proxied:
        env.update(MP_BUILD_PROXY="http://proxy.invalid:7890",
                   TEST_LOCAL_BASE="moviepilot-local:official-" + lock["id"][7:23],
                   TEST_BASE_ID=lock["id"],
                   TEST_NODE_ID="sha256:63f353576d0e76c02b332bae8d4ed04b7a99bd6645904072043c117986ef5e7c")
    result, calls = run(build, "--official", fail=fail)
    assert (result.returncode == 0) == (not fail), result.stderr
    assert ("OFFICIAL_CANDIDATE_VERIFY=OK" in result.stdout) == (not fail)
    builds = [c for c in calls if c[0] == "build"]
    assert len(builds) == 1
    assert "BASE_IMAGE=" + (env["TEST_LOCAL_BASE"] if proxied else lock["image"]) in builds[0]
    if proxied:
        assert any("--pull=never" in c and "moviepilot-local:node-22.16.0-63f353576d0e" in c for c in calls)
        assert all("proxy.invalid" not in str(c) for c in calls)
    assert "moviepilot-local:official-candidate" in builds[0]
    assert not any(c[0] in ("compose", "pull", "builder") for c in calls)
    aliases = [c[-1] for c in calls if c[0] == "tag"]
    assert aliases == ([env["TEST_LOCAL_BASE"], "moviepilot-local:node-22.16.0-63f353576d0e"] if proxied else [])
    assert all("moviepilot-local:base" not in c and "moviepilot-local:media-candidate" not in c for c in calls)
