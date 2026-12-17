import json
import os
from pathlib import Path
import subprocess

import pytest

HERE = Path(__file__).resolve().parents[1]


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.STDOUT, text=True).strip()


def init(repo, branch, files):
    repo.mkdir()
    git(repo, 'init', '-q', '-b', branch)
    git(repo, 'config', 'user.name', 'Fixture')
    git(repo, 'config', 'user.email', 'fixture@example.test')
    for name, content in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'base')
    return repo


def commit(repo, name, content):
    (repo / name).write_text(content)
    git(repo, 'add', name)
    git(repo, 'commit', '-qm', 'change')
    return git(repo, 'rev-parse', 'HEAD')


def fork(src, dest):
    subprocess.run(['git', 'clone', '-q', str(src), str(dest)], check=True)
    git(dest, 'config', 'user.name', 'Fixture')
    git(dest, 'config', 'user.email', 'fixture@example.test')
    git(dest, 'checkout', '-qb', 'security/hardened')
    return dest


@pytest.fixture
def setup(tmp_path):
    bin_dir = tmp_path / 'bin'; bin_dir.mkdir()
    log = tmp_path / 'build.log'
    docker = bin_dir / 'docker'
    docker.write_text('#!/bin/sh\n[ "$1" = info ]\n')
    docker.chmod(0o755)
    curl = bin_dir / 'curl'
    curl.write_text('#!/bin/sh\nif [ "${BAD_DIGEST:-0}" = 1 ]; then echo "{}"; else echo \'{"assets":[{"name":"dist.zip","digest":"sha256:' + 'a'*64 + '"}]}\'; fi\n')
    curl.chmod(0o755)
    base_mp = init(tmp_path/'mp-up', 'v3', {'version.py': "FRONTEND_VERSION = 'v3.3.4'\n", 'shared.txt': 'base\n'})
    base_plugin = init(tmp_path/'plugin-up', 'main', {'shared.txt': 'base\n'})
    resources = init(tmp_path/'resources', 'main', {'resource': 'fixture'})
    mp = fork(base_mp, tmp_path/'mp-fork')
    plugin = fork(base_plugin, tmp_path/'plugin-fork')
    commit(plugin, 'patch.txt', 'plugin patch\n')
    commit(plugin, 'package.v2.json', json.dumps({'CloudSubscribe': {'version':'1.7.24'}}))
    scriptdir = mp/'docker/hardened'; scriptdir.mkdir(parents=True)
    (scriptdir/'update.sh').write_bytes((HERE/'update.sh').read_bytes())
    (scriptdir/'build.sh').write_text('''#!/usr/bin/env bash
set -euo pipefail
if [[ -z "${MP_PLUGIN_REPO:-}" ]]; then
    printf 'stable %s\\n' "$*" > "$TEST_LOG"
    exit 0
fi
[ -f "$(git rev-parse --show-toplevel)/patch.txt" ]
[ -f "$MP_PLUGIN_REPO/patch.txt" ]
[ -f "$MP_PLUGIN_REPO/upstream.txt" ]
[ "$MP_PLUGIN_COMMIT" = "$(git -C "$MP_PLUGIN_REPO" rev-parse HEAD)" ]
printf '%s\\n' "$MP_FRONTEND_VERSION" "$MP_FRONTEND_SHA256" "$MP_RESOURCES_COMMIT" "${1:-build-only}" > "$TEST_LOG"
'''.replace('$(git rev-parse --show-toplevel)', '$(git -C "$(dirname "$0")" rev-parse --show-toplevel)'))
    (mp/'patch.txt').write_text('mp patch\n')
    git(mp, 'add', '.'); git(mp, 'commit', '-qm', 'local patch')
    commit(base_mp, 'upstream.txt', 'mp upstream\n')
    commit(base_plugin, 'upstream.txt', 'plugin upstream\n')
    urls = {'https://github.com/dsywnwlnbmdzs/MoviePilot.git':mp, 'https://github.com/dsywnwlnbmdzs/MoviePilot-Plugins.git':plugin, 'https://github.com/jxxghp/MoviePilot.git':base_mp, 'https://github.com/odomu/MoviePilot-Plugins.git':base_plugin, 'https://github.com/jxxghp/MoviePilot-Resources.git':resources}
    env = {**os.environ, 'PATH':str(bin_dir)+os.pathsep+os.environ['PATH'], 'TEST_LOG':str(log), 'GIT_CONFIG_COUNT':str(len(urls))}
    for i,(url, repo) in enumerate(urls.items()):
        env[f'GIT_CONFIG_KEY_{i}'] = f'url.{repo}.insteadOf'
        env[f'GIT_CONFIG_VALUE_{i}'] = url
    return mp, base_mp, plugin, resources, log, env


def run(setup, *args):
    mp, _, _, _, _, env = setup
    return subprocess.run(['bash', str(mp/'docker/hardened/update.sh'), *args], cwd=mp, env=env, capture_output=True, text=True)


def test_local_merges_keep_fork_unchanged(setup):
    mp, _, plugin, resources, log, _ = setup
    heads = git(mp, 'rev-parse', 'HEAD'), git(plugin, 'rev-parse', 'HEAD')
    result=run(setup,'--with-upstream')
    assert result.returncode == 0, result.stderr
    assert 'PLUGIN_SOURCE_REF=security/hardened' in result.stdout
    assert 'PLUGIN_STABLE_SHA=' in result.stdout
    assert 'UPSTREAM_MERGED_BRANCH=main ' in result.stdout
    assert 'UPSTREAM_MERGED_BRANCH=v3 ' in result.stdout
    assert log.read_text().splitlines() == ['v3.3.4', 'a'*64, git(resources,'rev-parse','HEAD'), 'build-only']
    assert heads == (git(mp,'rev-parse','HEAD'),git(plugin,'rev-parse','HEAD'))


def test_conflict_never_builds(setup):
    mp, upstream, _, _, log, _ = setup
    commit(mp, 'shared.txt', 'fork\n')
    commit(upstream, 'shared.txt', 'upstream\n')
    result=run(setup, '--with-upstream')
    assert result.returncode != 0 and 'UPSTREAM_MERGE_CONFLICT=YES' in result.stderr
    assert not log.exists()


def test_missing_frontend_digest_fails(setup):
    *_, log, env = setup
    env['BAD_DIGEST']='1'
    assert run(setup, '--with-upstream').returncode != 0
    assert not log.exists()


@pytest.mark.parametrize("args", [(), ("--start",), ("--require-cached-base", "--start")])
def test_stable_forwards_build_options_without_merging(setup, args):
    mp, upstream, _, _, log, _ = setup
    commit(mp, "shared.txt", "local")
    commit(upstream, "shared.txt", "upstream")
    result = run(setup, *args)
    assert result.returncode == 0, result.stderr
    assert log.read_text().strip() == ("stable " + " ".join(args)).strip()
    assert "UPSTREAM_MERGED_BRANCH" not in result.stdout


def test_upstream_preview_cannot_start(setup):
    assert run(setup, "--with-upstream", "--start").returncode == 2
    assert not setup[4].exists()
