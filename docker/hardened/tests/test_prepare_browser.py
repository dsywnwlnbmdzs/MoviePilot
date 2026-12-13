import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature

spec = importlib.util.spec_from_file_location('browser_build', Path(__file__).resolve().parents[1] / 'prepare_browser.py')
browser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser)
VERSION = '146.0.7680.177.5'
NAME = 'cloakbrowser-linux-x64.tar.gz'
PAYLOAD = b'\x1f\x8b' + b'fixture archive' * 512


def fixture(root, *, bad_signature=False, wrong_version=False, wrong_checksum=False):
    key = Ed25519PrivateKey.generate()
    checksum = hashlib.sha256(b'wrong' if wrong_checksum else PAYLOAD).hexdigest()
    manifest = ('version=' + ('1.2.3.4' if wrong_version else VERSION) + '\n' + checksum + '  ' + NAME + '\n').encode()
    sig = key.sign(manifest) if not bad_signature else b'0' * 64
    data = {'SHA256SUMS': manifest, 'SHA256SUMS.sig': sig, NAME: PAYLOAD}
    assets = {n: (i, len(d), hashlib.sha256(d).hexdigest()) for i, (n,d) in enumerate(data.items(), 1)}
    selected = (VERSION, NAME, assets)
    folder = root / ('chromium-' + VERSION)
    config = SimpleNamespace(check_platform_available=lambda: None, get_chromium_version=lambda: VERSION,
                             get_archive_name=lambda: NAME, get_binary_dir=lambda v: folder,
                             get_binary_path=lambda v: folder / 'chrome')
    def verify_checksum(path, expected):
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('checksum mismatch')
    def extract(path, directory, binary):
        directory.mkdir()
        binary.write_bytes(b'fake browser')
        binary.chmod(0o755)
    upstream = SimpleNamespace(_verify_signature=lambda raw, signature: key.public_key().verify(signature, raw),
                               _parse_manifest_version=lambda text: text.splitlines()[0].split('=', 1)[1],
                               _parse_checksums=lambda text: {line.split()[1]: line.split()[0] for line in text.splitlines()[1:]},
                               _verify_checksum=verify_checksum, _extract_archive=extract)
    return data, selected, config, upstream


def test_prefetch_fallback_cache_and_offline_install(tmp_path):
    root = tmp_path/'root'; root.mkdir()
    data, selected, config, upstream = fixture(root)
    calls = []
    def fetch(url, dest, size, api):
        calls.append(url)
        dest.write_bytes(b'{}' if api else data[dest.name])
    stage = tmp_path/'stage'
    browser.prefetch(tmp_path/'cache', stage, selected, fetch)
    assert len(calls) == 6
    browser.prefetch(tmp_path/'cache', tmp_path/'second', selected, lambda *a: pytest.fail('cache missed'))
    browser.install(root, stage, selected, config, upstream)
    assert (root/'chrome').read_bytes() == b'fake browser'


def test_fetch_failure_stops_before_large_download(tmp_path):
    data, selected, config, upstream = fixture(tmp_path)
    calls = []
    def fail(url, dest, size, api):
        calls.append(dest.name)
        raise browser.DownloadError('network failure')
    with pytest.raises(browser.DownloadError):
        browser.prefetch(tmp_path/'cache', tmp_path/'stage', selected, fail)
    assert calls == ['SHA256SUMS']*3


def test_verified_small_files_reused_after_archive_failure(tmp_path):
    data, selected, config, upstream = fixture(tmp_path)
    def fail_archive(url, dest, size, api):
        if dest.name == NAME:
            raise browser.DownloadError('network failure')
        dest.write_bytes(data[dest.name])
    with pytest.raises(browser.DownloadError):
        browser.prefetch(tmp_path/'cache', tmp_path/'stage', selected, fail_archive)
    calls = []
    def fetch(url, dest, size, api):
        calls.append(dest.name)
        dest.write_bytes(data[dest.name])
    browser.prefetch(tmp_path/'cache', tmp_path/'second', selected, fetch)
    assert calls == [NAME]


@pytest.mark.parametrize('opts,err', [({'bad_signature':True}, InvalidSignature), ({'wrong_version':True}, ValueError), ({'wrong_checksum':True}, ValueError)])
def test_offline_install_rejects_invalid_signed_assets(tmp_path, opts, err):
    root = tmp_path/'root'; root.mkdir()
    data, selected, config, upstream = fixture(root, **opts)
    stage = tmp_path/'stage'; stage.mkdir()
    for name, payload in data.items():
        (stage/name).write_bytes(payload)
    with pytest.raises(err):
        browser.install(root, stage, selected, config, upstream)
    assert not (root/'chrome').exists()


def test_changed_asset_rejected_before_extraction(tmp_path):
    root = tmp_path/'root'; root.mkdir()
    data, selected, config, upstream = fixture(root)
    stage = tmp_path/'stage'; stage.mkdir()
    for name, payload in data.items():
        (stage/name).write_bytes(payload)
    (stage/NAME).write_bytes(b'malicious')
    with pytest.raises(ValueError):
        browser.install(root, stage, selected, config, upstream)
    assert not (root/'chrome').exists()


@pytest.mark.parametrize('size,api,timeout', [(216, True, '20'), (216890134, False, '600')])
def test_curl_timeouts_and_tls(monkeypatch, tmp_path, size, api, timeout):
    def run(args, **kwargs):
        assert args[:2] == ['curl','-q']
        assert args[args.index('--max-time')+1] == timeout
        assert args[args.index('--proto-redir')+1] == '=https'
        assert '--insecure' not in args and '-k' not in args
        assert ('--header' in args) == api
        assert ('--speed-time' in args) == (size >= 4096)
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(browser.subprocess,'run',run)
    monkeypatch.setattr(browser, 'run_large', lambda args, dest, size: run(args).returncode)
    browser.fetch('https://example.invalid/file', tmp_path/'file', size, api)


def test_bad_cache_permissions_are_rejected(tmp_path):
    cache = tmp_path/'cache'; cache.mkdir(mode=0o755)
    _, selected, _, _ = fixture(tmp_path)
    with pytest.raises(ValueError):
        browser.prefetch(cache, tmp_path/'stage', selected)


def test_interrupted_archive_is_resumed(tmp_path, capsys):
    data, selected, _, _ = fixture(tmp_path)
    cache = tmp_path/'cache'
    def interrupt(url, dest, size, api):
        if dest.name == NAME:
            dest.write_bytes(data[NAME][:1024])
            raise KeyboardInterrupt
        dest.write_bytes(data[dest.name])
    with pytest.raises(KeyboardInterrupt):
        browser.prefetch(cache, tmp_path/'first', selected, interrupt)
    partial = cache/VERSION/'.partial'/NAME
    assert partial.read_bytes() == data[NAME][:1024]
    def resume(url, dest, size, api):
        assert dest == partial
        assert dest.stat().st_size == 1024
        with dest.open('ab') as stream:
            stream.write(data[NAME][1024:])
    stage = tmp_path/'second'
    browser.prefetch(cache, stage, selected, resume)
    assert (stage/NAME).read_bytes() == data[NAME]
    assert not partial.exists()


def test_large_fetch_resumes_and_keeps_network_partial(monkeypatch, tmp_path, capsys):
    dest = tmp_path/'archive'
    dest.write_bytes(b'\x1f\x8b' + b'a'*1024)
    def run(args, path, size):
        assert args[args.index('--continue-at')+1] == '-'
        with path.open('ab') as f:
            f.write(b'b'*100)
        return 28
    monkeypatch.setattr(browser, 'run_large', run)
    with pytest.raises(browser.DownloadError, match='curl exit 28'):
        browser.fetch('https://example.invalid/file', dest, 8192)
    assert dest.stat().st_size == 1126
    assert 'BROWSER_RESUME=' in capsys.readouterr().out


def test_range_unsupported_restarts_once(monkeypatch, tmp_path):
    dest = tmp_path/'archive'
    dest.write_bytes(b'\x1f\x8b' + b'a'*1024)
    calls = []
    def run(args, path, size):
        calls.append('--continue-at' in args)
        if len(calls) == 1:
            return 33
        assert not path.exists()
        path.write_bytes(b'\x1f\x8b' + b'b'*8190)
        return 0
    monkeypatch.setattr(browser, 'run_large', run)
    browser.fetch('https://example.invalid/file', dest, 8192)
    assert calls == [True, False]
    assert dest.stat().st_size == 8192


def test_invalid_partial_discarded(tmp_path):
    path = tmp_path/'partial'
    path.write_bytes(b'{"metadata": true}')
    assert browser.preserve_partial(path, 8192) == 0
    assert not path.exists()


def test_real_child_progress(monkeypatch, tmp_path, capsys):
    dest = tmp_path/'archive'
    monkeypatch.setattr(browser, 'PROGRESS_INTERVAL', 0.03)
    monkeypatch.setattr(browser, 'STALL_SECONDS', 1)
    code = "import sys,time; from pathlib import Path; p=Path(sys.argv[1]); p.write_bytes(b'x'*4096); time.sleep(.12); p.write_bytes(b'x'*8192)"
    assert browser.run_large([sys.executable, '-c', code, str(dest)], dest, 8192) == 0
    out = capsys.readouterr().out
    assert '(50.0%)' in out and '(100.0%)' in out


def test_real_child_stall_is_killed(monkeypatch, tmp_path, capsys):
    dest = tmp_path/'archive'
    monkeypatch.setattr(browser, 'PROGRESS_INTERVAL', 0.03)
    monkeypatch.setattr(browser, 'STALL_SECONDS', 0.12)
    start = time.monotonic()
    with pytest.raises(browser.DownloadError, match='No browser download progress'):
        browser.run_large([sys.executable, '-c', 'import time; time.sleep(10)'], dest, 8192)
    assert time.monotonic() - start < 2
    assert 'BROWSER_PROGRESS=' in capsys.readouterr().out


def test_complete_partial_is_promoted_without_network(tmp_path):
    data, selected, _, _ = fixture(tmp_path)
    cache = tmp_path/'cache'
    for directory in (cache, cache/VERSION, cache/VERSION/'.partial'):
        directory.mkdir(mode=0o700)
    for name in ('SHA256SUMS', 'SHA256SUMS.sig'):
        (cache/VERSION/name).write_bytes(data[name])
    (cache/VERSION/'.partial'/NAME).write_bytes(data[NAME])
    stage = tmp_path/'stage'
    browser.prefetch(cache, stage, selected, lambda *args: pytest.fail('network used'))
    assert (stage/NAME).read_bytes() == data[NAME]
