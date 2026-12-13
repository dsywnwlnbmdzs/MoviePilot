"""Verify build-provided dependencies without invoking an installer."""
from pathlib import Path


def verify_preinstalled(files):
    from packaging.requirements import Requirement
    from app.adapters.system.plugin.dependency import PluginDependencyInstaller
    from app.adapters.system.plugin.manifest import load_dependency_file

    try:
        checker = PluginDependencyInstaller()
        installed = checker._installed_packages()
        for path in files:
            path = Path(path)
            if path.name != "requirements.txt":
                return False, "Hardened mode only accepts reviewed requirements.txt manifests."
            requirements = []
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                req = Requirement(line)
                if req.url:
                    return False, "Hardened mode rejects direct URL plugin requirements."
                requirements.append(req)
            manifest = load_dependency_file(path)
            if {str(r) for r in requirements} != {str(r) for r in manifest.dependencies}:
                return False, "Hardened mode: manifest parser disagreement."
            for req in requirements:
                if req.marker and not req.marker.evaluate():
                    continue
                if not checker._requirement_satisfied(req, installed):
                    return False, "Hardened mode: a required package is missing; rebuild the image."
        return True, ""
    except Exception:
        return False, "Hardened mode: dependency verification failed; rebuild the image."
