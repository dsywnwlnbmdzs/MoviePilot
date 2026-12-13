import importlib.util
from pathlib import Path
import subprocess
import sys
import types

import pytest

spec = importlib.util.spec_from_file_location("checks", Path(__file__).resolve().parents[1] / "verify_build_inputs.py")
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)

EXPECTED = "The package `oss2` requires `crcmod>=1.7`, but it's not installed"
BASE = {"oss2": "2.19.1", "crcmod-plus": "2.3.1"}


def setup(monkeypatch, *, versions=None, code=1, issues=None):
    monkeypatch.setattr(checks, "distributions", lambda: BASE if versions is None else versions)
    problems = [EXPECTED] if issues is None else issues
    summary = "Found 1 incompatibility" if len(problems) == 1 else f"Found {len(problems)} incompatibilities"
    def run(*args, **kwargs):
        assert "--offline" in args[0] and "--no-config" in args[0]
        output = "Using Python 3.14.7 environment at: /opt/venv\nChecked 220 packages in 3ms\n"
        if code:
            output += "\n".join([summary, *problems])
        return subprocess.CompletedProcess(args[0], code, "", output)
    monkeypatch.setattr(checks.subprocess, "run", run)
    invoked = []
    monkeypatch.setattr(checks, "check_crcmod_replacement", lambda: invoked.append(True))
    return invoked


def test_exact_exception_checks_native_replacement(monkeypatch):
    called = setup(monkeypatch)
    checks.verify_dependencies()
    assert called == [True]


@pytest.mark.parametrize("kwargs", [
    {"issues": [EXPECTED, "The package `other` requires `missing`, but it's not installed"]},
    {"issues": ["The package `other` requires `crcmod>=1.7`, but it's not installed"]},
    {"issues": ["The package `oss2` requires `crcmod>=2`, but it's not installed"]},
    {"issues": [EXPECTED, "unexpected error"]},
    {"versions": {"oss2": "2.19.1"}},
    {"versions": {"oss2": "2.19.2", "crcmod-plus": "2.3.1"}},
    {"versions": {"oss2": "2.19.1", "crcmod-plus": "2.4.0"}},
    {"versions": {**BASE, "crcmod": "1.7"}, "code": 0},
    {"code": 2},
])
def test_other_failures_are_not_suppressed(monkeypatch, kwargs):
    called = setup(monkeypatch, **kwargs)
    with pytest.raises(ValueError):
        checks.verify_dependencies()
    assert not called


def test_clean_environment_passes(monkeypatch):
    called = setup(monkeypatch, versions={}, code=0)
    checks.verify_dependencies()
    assert not called


def test_native_probe_failure_stops_build(monkeypatch):
    setup(monkeypatch)
    def broken():
        raise ImportError("native probe failed")
    monkeypatch.setattr(checks, "check_crcmod_replacement", broken)
    with pytest.raises(ImportError):
        checks.verify_dependencies()


@pytest.mark.parametrize("native,value,ok", [(True, 0xCBF43926, True), (False, 0xCBF43926, False), (True, 0, False)])
def test_native_probe(monkeypatch, native, value, ok):
    # Stub imports: verify the fail-closed logic, not the native library itself.
    parent = types.ModuleType("crcmod")
    parent.mkCrcFun = lambda *a, **kw: lambda data: value
    impl = types.ModuleType("crcmod.crcmod")
    impl._usingExtension = native
    monkeypatch.setitem(sys.modules, "crcmod", parent)
    monkeypatch.setitem(sys.modules, "crcmod.crcmod", impl)
    monkeypatch.setitem(sys.modules, "oss2", types.ModuleType("oss2"))
    if ok:
        checks.check_crcmod_replacement()
    else:
        with pytest.raises(ValueError):
            checks.check_crcmod_replacement()
