import importlib.util
import os
from pathlib import Path
import stat

import pytest

spec = importlib.util.spec_from_file_location('checks', Path(__file__).resolve().parents[1] / 'verify_build_inputs.py')
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)


def test_unchanged_tree_does_not_chmod(tmp_path, monkeypatch, capsys):
    root = tmp_path/'venv'; root.mkdir(mode=0o755)
    for name, mode in [('module.py', 0o644), ('script', 0o755), ('directory', 0o755)]:
        path = root/name
        if name == 'directory':
            path.mkdir()
        else:
            path.write_text('content')
        path.chmod(mode)
    def unexpected(*args, **kwargs):
        pytest.fail('unchanged file would be copied up')
    monkeypatch.setattr(Path, 'chmod', unexpected)
    checks.seal_permissions(root)
    assert 'IMAGE_PERMISSION_CHANGES=0' in capsys.readouterr().out


def test_only_incorrect_modes_changed(tmp_path, monkeypatch):
    root = tmp_path/'venv'; root.mkdir(); root.chmod(0o700)
    modes = {'data': (0o666, 0o644), 'exe': (0o700, 0o755), 'normal': (0o644, 0o644), 'readonly': (0o400, 0o444)}
    for name, (before, _) in modes.items():
        p = root/name; p.write_text('content'); p.chmod(before)
    orig = Path.chmod
    changed = []
    def record(path, mode, **kwargs):
        changed.append(path.name)
        orig(path, mode, **kwargs)
    monkeypatch.setattr(Path, 'chmod', record)
    checks.seal_permissions(root)
    assert set(changed) == {'venv', 'data', 'exe', 'readonly'}
    assert stat.S_IMODE(root.stat().st_mode) == 0o755
    for name, (_, after) in modes.items():
        assert stat.S_IMODE((root/name).stat().st_mode) == after


def test_links_not_followed(tmp_path):
    root = tmp_path/'venv'; root.mkdir()
    external = tmp_path/'external'; external.mkdir(); external.chmod(0o777)
    target = external/'data'; target.write_text('content'); target.chmod(0o600)
    (root/'directory-link').symlink_to(external, target_is_directory=True)
    (root/'file-link').symlink_to(target)
    checks.seal_permissions(root)
    assert stat.S_IMODE(external.stat().st_mode) == 0o777
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_symlink_root_rejected(tmp_path):
    directory = tmp_path/'actual'; directory.mkdir()
    link = tmp_path/'link'; link.symlink_to(directory, target_is_directory=True)
    with pytest.raises(ValueError, match='Invalid permissions root'):
        checks.seal_permissions(link)


def test_special_file_rejected(tmp_path):
    os.mkfifo(tmp_path/'pipe')
    with pytest.raises(ValueError, match='special file'):
        checks.seal_permissions(tmp_path)
