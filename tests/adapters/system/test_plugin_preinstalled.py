"""Tests for immutable, preinstalled plugin dependency verification."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from packaging.requirements import Requirement
from packaging.version import Version

from app.adapters.system.plugin import preinstalled


class FakeMetadata(dict):
    """Minimal importlib.metadata metadata mapping."""

    def get_all(self, key: str):
        value = self.get(key)
        if value is None:
            return None
        return value if isinstance(value, list) else [value]


class FakeDistribution:
    """Distribution metadata used by the dependency graph tests."""

    def __init__(self, name: str, version: str, *, extras=None, requires=None):
        self.version = version
        self.metadata = FakeMetadata(
            {
                "Name": name,
                "Provides-Extra": list(extras or []),
                "Requires-Dist": list(requires or []),
            }
        )


def _installed(*items: FakeDistribution):
    versions = {item.metadata["Name"].lower().replace("_", "-"): Version(item.version) for item in items}
    metadata = {item.metadata["Name"].lower().replace("_", "-"): item for item in items}
    return versions, metadata


def test_requirement_satisfied_checks_transitive_dependencies_and_markers():
    root = FakeDistribution("root-package", "2.1", requires=["leaf>=1; python_version >= '3.0'"])
    leaf = FakeDistribution("leaf", "1.5")
    installed, metadata = _installed(root, leaf)

    assert preinstalled._requirement_satisfied(
        Requirement("root-package>=2"), installed, metadata
    )


def test_requirement_rejects_missing_and_incompatible_versions():
    installed, metadata = _installed(FakeDistribution("demo", "1.0"))

    assert not preinstalled._requirement_satisfied(
        Requirement("absent>=1"), installed, metadata
    )
    assert not preinstalled._requirement_satisfied(
        Requirement("demo>=2"), installed, metadata
    )


def test_requirement_rejects_direct_urls_and_missing_distribution_metadata():
    installed, metadata = _installed(FakeDistribution("demo", "1.0"))

    assert not preinstalled._requirement_satisfied(
        Requirement("demo @ https://example.invalid/demo.whl"), installed, metadata
    )
    assert not preinstalled._requirement_satisfied(
        Requirement("demo>=1"), installed, {}
    )


def test_requirement_validates_extras_and_their_marked_dependencies():
    root = FakeDistribution(
        "root-package",
        "2.1",
        extras=["fast"],
        requires=["leaf>=1; extra == 'fast'"],
    )
    leaf = FakeDistribution("leaf", "1.5")
    installed, metadata = _installed(root, leaf)

    assert preinstalled._requirement_satisfied(
        Requirement("root-package[fast]>=2"), installed, metadata
    )
    assert not preinstalled._requirement_satisfied(
        Requirement("root-package[missing]>=2"), installed, metadata
    )


def test_requirement_handles_dependency_cycles():
    first = FakeDistribution("first", "1.0", requires=["second>=1"])
    second = FakeDistribution("second", "1.0", requires=["first>=1"])
    installed, metadata = _installed(first, second)

    assert preinstalled._requirement_satisfied(
        Requirement("first>=1"), installed, metadata
    )


def _manifest(monkeypatch, requirements):
    monkeypatch.setattr(
        preinstalled,
        "load_dependency_file",
        lambda _path: SimpleNamespace(dependencies=requirements),
    )


def test_verify_preinstalled_accepts_matching_installed_manifest(tmp_path, monkeypatch):
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("demo>=1\n", encoding="utf-8")
    distribution = FakeDistribution("demo", "1.2")
    monkeypatch.setattr(preinstalled, "distributions", lambda: [distribution])
    _manifest(monkeypatch, [Requirement("demo>=1")])

    assert preinstalled.verify_preinstalled([manifest]) == (True, "")


def test_verify_preinstalled_rejects_missing_dependency(tmp_path, monkeypatch):
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("demo>=1\n", encoding="utf-8")
    monkeypatch.setattr(preinstalled, "distributions", lambda: [])
    _manifest(monkeypatch, [Requirement("demo>=1")])

    ok, message = preinstalled.verify_preinstalled([manifest])
    assert not ok
    assert "missing" in message


def test_verify_preinstalled_rejects_direct_url_before_install_lookup(tmp_path, monkeypatch):
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("demo @ https://example.invalid/demo.whl\n", encoding="utf-8")
    monkeypatch.setattr(preinstalled, "distributions", lambda: [])
    _manifest(monkeypatch, [])

    ok, message = preinstalled.verify_preinstalled([manifest])
    assert not ok
    assert "direct URL" in message


def test_verify_preinstalled_rejects_unreviewed_filename(tmp_path, monkeypatch):
    manifest = tmp_path / "constraints.txt"
    manifest.write_text("demo>=1\n", encoding="utf-8")
    monkeypatch.setattr(preinstalled, "distributions", lambda: [])
    ok, message = preinstalled.verify_preinstalled([manifest])

    assert not ok
    assert "requirements.txt" in message


def test_verify_preinstalled_rejects_manifest_parser_disagreement(tmp_path, monkeypatch):
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("demo>=1\n", encoding="utf-8")
    monkeypatch.setattr(preinstalled, "distributions", lambda: [])
    _manifest(monkeypatch, [Requirement("other>=1")])

    ok, message = preinstalled.verify_preinstalled([manifest])
    assert not ok
    assert "parser disagreement" in message


def test_verify_preinstalled_skips_inactive_environment_markers(tmp_path, monkeypatch):
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("demo>=1; python_version < '2.0'\n", encoding="utf-8")
    monkeypatch.setattr(preinstalled, "distributions", lambda: [])
    _manifest(monkeypatch, [Requirement("demo>=1; python_version < '2.0'")])

    assert preinstalled.verify_preinstalled([manifest]) == (True, "")


def test_verify_preinstalled_fails_closed_on_unreadable_or_invalid_manifest(tmp_path, monkeypatch):
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("not a valid requirement !!!\n", encoding="utf-8")
    monkeypatch.setattr(preinstalled, "distributions", lambda: [])

    ok, message = preinstalled.verify_preinstalled([manifest])
    assert not ok
    assert "verification failed" in message
