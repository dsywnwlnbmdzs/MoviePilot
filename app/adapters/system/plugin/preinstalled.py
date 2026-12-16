"""Verify build-provided dependencies without invoking an installer.

This module deliberately has no dependency on PluginDependencyInstaller or
PluginRuntimeHealth: it is called by the health adapter during plugin startup,
so keeping the verifier independent prevents an import cycle.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from importlib.metadata import Distribution, distributions
from pathlib import Path

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from app.adapters.system.plugin.manifest import load_dependency_file


def _requirement_satisfied(
    requirement: Requirement,
    installed: Mapping[str, Version],
    metadata_by_name: Mapping[str, Distribution],
    seen: set[tuple[str, tuple[str, ...]]] | None = None,
) -> bool:
    name = canonicalize_name(requirement.name)
    version = installed.get(name)
    if version is None or not requirement.specifier.contains(version, prereleases=True):
        return False
    if requirement.url:
        # Hardened plugin manifests and their transitive dependencies must not
        # introduce mutable direct-URL sources into a prebuilt image.
        return False

    distribution = metadata_by_name.get(name)
    if distribution is None:
        return False
    extras = tuple(sorted(canonicalize_name(extra) for extra in requirement.extras))
    if extras:
        provided = {
            canonicalize_name(extra)
            for extra in distribution.metadata.get_all("Provides-Extra") or []
        }
        if not set(extras).issubset(provided):
            return False

    visited = seen if seen is not None else set()
    marker = (name, extras)
    if marker in visited:
        return True
    visited.add(marker)

    environment = default_environment()
    for raw_dependency in distribution.metadata.get_all("Requires-Dist") or []:
        dependency = Requirement(raw_dependency)
        if dependency.marker is not None:
            if "extra" in str(dependency.marker):
                if not any(
                    dependency.marker.evaluate({**environment, "extra": extra})
                    for extra in extras
                ):
                    continue
            elif not dependency.marker.evaluate(environment):
                continue
        if not _requirement_satisfied(dependency, installed, metadata_by_name, visited):
            return False
    return True


def verify_preinstalled(files: Sequence[str | Path]) -> tuple[bool, str]:
    """Validate every reviewed requirements manifest against installed wheels."""
    try:
        installed: dict[str, Version] = {}
        metadata_by_name: dict[str, Distribution] = {}
        for item in distributions():
            name = item.metadata.get("Name")
            if not name:
                continue
            normalized = canonicalize_name(name)
            try:
                version = Version(item.version)
            except InvalidVersion:
                continue
            if normalized not in installed or version > installed[normalized]:
                installed[normalized] = version
                metadata_by_name[normalized] = item

        for source in files:
            path = Path(source)
            if path.name != "requirements.txt":
                return False, "Hardened mode only accepts reviewed requirements.txt manifests."
            requirements: list[Requirement] = []
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                requirement = Requirement(line)
                if requirement.url:
                    return False, "Hardened mode rejects direct URL plugin requirements."
                requirements.append(requirement)

            manifest = load_dependency_file(path)
            if {str(item) for item in requirements} != {
                str(item) for item in manifest.dependencies
            }:
                return False, "Hardened mode: manifest parser disagreement."

            for requirement in requirements:
                if requirement.marker and not requirement.marker.evaluate(default_environment()):
                    continue
                if not _requirement_satisfied(requirement, installed, metadata_by_name):
                    return False, "Hardened mode: a required package is missing; rebuild the image."
        return True, ""
    except Exception:
        return False, "Hardened mode: dependency verification failed; rebuild the image."
