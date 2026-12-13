import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import subprocess

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature

spec = importlib.util.spec_from_file_location('browser_build', Path(__file__).resolve().parents[1] / 'prepare_browser.py')
browser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser)
VERSION = '146.0.7680.177.5'
NAME = 'cloakbrowser-linux-x64.tar.gz'
PAYLOAD = b'fixture archive'


def fixture(root, *, wrong_version=False, wrong_checksum=False, bad_signature=False, missing_entry=False, fail_primary=False, fail_both=False, fail_archive=False):
    key = Ed25519PrivateKey.generate()
    checksum = hashlib.sha256(b'wrong' if wrong_checksum else PAYLOAD).hexdigest()
    manifest = ('version=' + ('1.2.3.4' if wrong_version else VERSION) + '\n' + checksum + '  ' + ('other.tar.gz' if missing_entry else NAME) + '\n').encode()
    sig = key.sign(manifest)
    if bad_signature:
        sig = b'0' * 64
    folder = root / ('chromium-' + VERSION)
    config = SimpleNamespace(check_platform_available=lambda: None, get_chromium_version=lambda: VERSION,
                             get_archive_name=lambda: NAME, get_binary_dir=lambda v: folder,
                             get_binary_path=lambda v: folder / 'chrome')
    calls = []
    def fetch(url, dest):
        calls.append(url)
        if fail_both or (fail_primary and 'cloakbrowser.dev' in url) or (fail_archive and url.endswith(NAME) and 'cloakbrowser.dev' in url):
            raise browser.DownloadError('test connection failure')
        dest.write_bytes(manifest if url.endswith('SHA256SUMS') else sig if url.endswith('.sig') else PAYLOAD)
    def verify_checksum(path, expected):
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('checksum mismatch')
    def extract(path, directory, binary):
        calls.append('extract')
        directory.mkdir()
        binary.write_bytes(b'fake browser')
        binary.chmod(0o755)
    upstream = SimpleNamespace(_verify_signature=lambda raw, signature: key.public_key().verify(signature, raw),
                               _parse_manifest_version=lambda text: text.splitlines()[0].split('=', 1)[1],
                               _parse_checksums=lambda text: {line.split()[1]: line.split()[0] for line in text.splitlines()[1:]},
                               _verify_checksum=verify_checksum, _extract_archive=extract)
    return config, upstream, fetch, calls


@pytest.mark.parametrize('opts', [{}, {'fail_primary':True}, {'fail_archive':True}])
def test_signed_browser_and_transport_fallback(tmp_path, opts):
    config, upstream, fetch, calls = fixture(tmp_path, **opts)
    browser.prepare(tmp_path, config, upstream, fetch)
    assert (tmp_path/'chrome').is_symlink()
    assert (tmp_path/'chrome').read_bytes() == b'fake browser'
    assert calls[-1] == 'extract'
    if opts:
        assert any('github.com/CloakHQ' in url for url in calls)


@pytest.mark.parametrize('opts,err', [({'bad_signature':True}, InvalidSignature), ({'wrong_version':True}, ValueError),
                                      ({'wrong_checksum':True}, ValueError), ({'missing_entry':True}, ValueError)])
def test_verification_failures_never_fall_back_or_extract(tmp_path, opts, err):
    config, upstream, fetch, calls = fixture(tmp_path, **opts)
    with pytest.raises(err):
        browser.prepare(tmp_path, config, upstream, fetch)
    assert 'extract' not in calls
    assert not any('github.com' in url for url in calls)
    assert not (tmp_path/'chrome').exists()


def test_all_network_failures_stop_build(tmp_path):
    config, upstream, fetch, calls = fixture(tmp_path, fail_both=True)
    with pytest.raises(browser.DownloadError):
        browser.prepare(tmp_path, config, upstream, fetch)
    assert len(calls) == 2
    assert not (tmp_path/'chrome').exists()


def test_existing_unverified_cache_rejected(tmp_path):
    config, upstream, fetch, calls = fixture(tmp_path)
    config.get_binary_dir(VERSION).mkdir()
    with pytest.raises(ValueError):
        browser.prepare(tmp_path, config, upstream, fetch)
    assert calls == []


def test_curl_uses_verified_https_and_retries(monkeypatch, tmp_path):
    def run(args, **kwargs):
        assert args[:2] == ['curl','-q']
        assert '--http1.1' in args and '--retry-all-errors' in args
        assert args[args.index('--proto-redir')+1] == '=https'
        assert args[args.index('--proto')+1] == '=https'
        assert '--insecure' not in args and '-k' not in args
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(browser.subprocess,'run',run)
    browser.fetch('https://example.invalid/file', tmp_path/'file')


def test_partial_download_removed(monkeypatch, tmp_path):
    dest = tmp_path/'file'
    dest.write_bytes(b'partial')
    monkeypatch.setattr(browser.subprocess,'run',lambda *a, **k: subprocess.CompletedProcess(a[0], 35))
    with pytest.raises(browser.DownloadError):
        browser.fetch('https://example.invalid/file', dest)
    assert not dest.exists()
