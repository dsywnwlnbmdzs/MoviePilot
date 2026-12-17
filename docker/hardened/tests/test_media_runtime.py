import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("registry_pull", HERE / "registry_pull.py")
registry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registry)


class RuntimeTests(unittest.TestCase):
    def shell(self, script, *args):
        return subprocess.run(["bash", "-euo", "pipefail", "-c",
                               'source "$1/runtime_image.sh"; source "$1/media-space.sh"; ' + script,
                               "_", str(HERE), *args], text=True, capture_output=True, check=True).stdout

    def test_reuse_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                "-C", tmp, *args], check=True, capture_output=True)
            git("init")
            (root / "docker/hardened").mkdir(parents=True)
            script = root / "docker/hardened/build.sh"
            source = root / "main.py"
            dep = root / "docker/hardened/req"
            def fingerprint():
                git("add", ".")
                git("commit", "-m", "fixture")
                return self.shell('root="$2"; head=HEAD; resources_commit=r; frontend_version=v; '
                                  'frontend_sha=f; runtime_fingerprint "$3"', tmp, str(dep))
            dep.write_text("a")
            script.write_text("plugin 1")
            source.write_text("mp1")
            first = fingerprint()
            script.write_text("plugin 2")
            self.assertEqual(first, fingerprint())
            source.write_text("mp2")
            second = fingerprint()
            self.assertNotEqual(first, second)
            dep.write_text("b")
            self.assertNotEqual(second, fingerprint())

    def test_cleanup_exclusions(self):
        for protected in ("moviepilot-local:media", "moviepilot-local:media-previous", "container", "wrong"):
            self.shell("""
image_id() {
    if [[ "$1" == preview || "$1" == "$protect" ]]; then echo sha256:test; fi
    return 0
}
docker() {
    [[ "$1" == ps ]] || exit 90
    if [[ "$protect" == container ]]; then echo busy; fi
    return 0
}
protect="$2"
expected=sha256:test
if [[ "$protect" == wrong ]]; then expected=other; fi
remove_preview preview "$expected"
""", protected)

    def test_roll_back_only_moviepilot(self):
        log = self.shell("""
compose_file=compose; current_image=old; candidate_image=new
root=.; plugin_commit=p; plugin_version=v
docker() { echo "$*"; }
python3() { [[ "$2" == wait ]]; }
if start_published; then exit 91; fi
""")
        self.assertIn("tag old moviepilot-local:media", log)
        self.assertEqual(log.count("up -d --no-deps moviepilot"), 2)
        self.assertIn("IMAGE_ROLLBACK=OK", log)

    def test_cache_skips_network(self):
        self.assertIn("RUNTIME_CACHE=HIT", self.shell("""
check_runtime() { return 0; }
python3() { exit 91; }
fetch_runtime
"""))

    def test_wrong_platform_or_key(self):
        data = dict(os="linux", architecture="amd64", config={"Labels": {"org.moviepilot.runtime.key": "x"}})
        registry.check_config(data, "x")
        with self.assertRaises(ValueError):
            registry.check_config(data, "y")
        data["architecture"] = "arm64"
        with self.assertRaises(ValueError):
            registry.check_config(data, "x")

    def test_proxy_only(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(ValueError):
            registry.download("https://ghcr.io", Path("unused"))
        with patch.dict("os.environ", {"https_proxy": "http://proxy:8080", "NO_PROXY": "*"}), \
                patch.object(registry.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"200")) as call:
            registry.download("https://ghcr.io", Path("unused"), "Bearer example")
            self.assertEqual(call.call_args.kwargs["env"]["NO_PROXY"], "")
            self.assertNotIn("example", repr(call.call_args.args))

    def test_corrupt_layer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layer"
            path.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                registry.verify(path, "sha256:" + "0" * 64)


if __name__ == "__main__":
    unittest.main()
