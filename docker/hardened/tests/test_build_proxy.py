import json
import os
from pathlib import Path
import subprocess

import pytest

HELPER = Path(__file__).resolve().parents[1] / 'build_proxy.sh'
NAMES = ('http_proxy', 'https_proxy', 'no_proxy', 'all_proxy')


def collect(overrides):
    env = {k: v for k, v in os.environ.items() if k.lower() not in NAMES}
    env.update(overrides)
    script = '''set -eu
source "$1"
python3 - "${build_proxy_args[@]}" -- "${frontend_proxy_env[@]}" <<'PY'
import json, os, sys
args = sys.argv[1:]
i = args.index('--')
print(json.dumps([args[:i], args[i+1:], {k:v for k,v in os.environ.items() if k.lower() in ('http_proxy','https_proxy','no_proxy','all_proxy')}]))
PY
'''
    result = subprocess.run(['bash', '-c', script, 'test', str(HELPER)], env=env,
                            capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def test_no_proxy_is_not_injected():
    assert collect({}) == [[], [], {}]


@pytest.mark.parametrize('name', NAMES)
@pytest.mark.parametrize('uppercase', [True, False])
def test_supplied_proxy_forwarded_by_name_only(name, uppercase):
    value = 'fixture-value'
    build, frontend, env = collect({name.upper() if uppercase else name: value})
    assert build == ['--build-arg', name, '--build-arg', name.upper()]
    assert frontend == ['-e', name, '-e', name.upper()]
    assert env == {name: value, name.upper(): value}


def test_lowercase_precedence_and_multiple_variables():
    build, frontend, env = collect({'HTTP_PROXY': 'old', 'http_proxy': 'new',
                                   'HTTPS_PROXY': 'tls', 'NO_PROXY': 'local'})
    assert env['HTTP_PROXY'] == env['http_proxy'] == 'new'
    assert env['HTTPS_PROXY'] == env['https_proxy'] == 'tls'
    assert env['NO_PROXY'] == env['no_proxy'] == 'local'
    assert len(build) == len(frontend) == 12
