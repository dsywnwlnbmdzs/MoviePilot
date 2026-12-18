"""Exercise the update CLI without a daemon, systemd or root."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]


class MediaCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.here = self.root / "docker/hardened"
        self.here.mkdir(parents=True)
        self.cli = self.here / "media-update.sh"
        self.trace = self.root / "trace"
        for name in ("media-space.sh", "media_log.py"):
            shutil.copy(HERE / name, self.here)
        self.cli.write_text((HERE / self.cli.name).read_text().replace(
            "$EUID == 0", "1 == 1").replace("/var/log/mp-media-update", str(self.root / "logs"))
            .replace("/var/cache/mp-media-update", str(self.root / "scratch"))
            .replace("/run/lock/mp-media-update.lock", str(self.root / "lock")))
        self.stub("git", """
case "$1" in
    rev-parse) if [[ "$2" == --git-path ]]; then echo proxy; else printf '%040d\\n' 1; fi ;;
    branch) echo security/hardened ;;
esac
""")
        self.stub("sudo", "exit 0")
        self.stub("df", "printf 'Avail\\n20000M\\n'")
        self.stub("docker", """
case "$*" in
    "image inspect "*":media") echo current ;;
    "image inspect "*":media-previous") echo previous ;;
    "info "*) echo /tmp ;;
    "builder prune -af") echo 'https://example.test?token=abc 192.0.2.1:80' >&2; exit "${FAIL:-0}" ;;
esac
""")
        self.env = dict(os.environ, PATH=str(self.bin)+":"+os.environ["PATH"],
                        TRACE=str(self.trace), MP_BUILD_PROXY="http://proxy:8000")

    def stub(self, name, script):
        file = self.bin / name
        file.write_text('#!/bin/bash\necho "' + name + ' $*" >> "$TRACE"\n' + script)
        file.chmod(0o755)

    def invoke(self, *args, rc=0):
        result = subprocess.run(["bash", self.cli, *args], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
        return result.stdout

    def test_help_has_no_side_effects(self):
        help_text = self.invoke()
        for option in ("--help", "-h"):
            self.assertEqual(self.invoke(option), help_text)
        for command in ("update", "background", "logs", "status", "disk", "clean", "rollback"):
            self.assertIn("--"+command, help_text)
        for args in (("--unknown",), ("--clean", "--update"), ("--help", "x"), ("",)):
            self.invoke(*args, rc=2)
        self.assertFalse(self.trace.exists())
        self.assertFalse((self.root / "logs").exists())

    def test_explicit_update(self):
        self.invoke("--update")
        self.assertIn("--deploy ", self.trace.read_text())
        self.assertNotIn("systemd-run", self.trace.read_text())
        self.invoke("--background")
        self.assertIn("systemd-run --unit=mp-media-update", self.trace.read_text())

    def test_self_update_runs_new_script_once(self):
        # Use Git itself to replace the running script, with no network or sudo.
        git = shutil.which("git")
        self.assertIsNotNone(git)
        remote = self.root / "origin"
        remote.mkdir()

        def run_git(directory, *args):
            return subprocess.run([git, "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                   "-C", directory, *args], check=True, capture_output=True,
                                  text=True).stdout.strip()

        run_git(remote, "init", "-b", "security/hardened")
        entry = remote / "docker/hardened/media-update.sh"
        entry.parent.mkdir(parents=True)
        source = self.cli.read_text()
        entry.write_text(source)
        run_git(remote, "add", ".")
        run_git(remote, "commit", "-m", "initial script")
        work = self.root / "checkout"
        run_git(self.root, "clone", str(remote), str(work))
        self.cli = work / "docker/hardened/media-update.sh"
        self.env["REAL_GIT"] = git
        self.stub("git", 'exec "$REAL_GIT" "$@"')
        for mode in ("--background", "--update"):
            with self.subTest(mode=mode):
                # The new launcher must handle this invocation, not just the next one.
                marker = "NEW_LAUNCHER=" + mode
                entry.write_text(source.replace("sudo systemd-run", "echo " + marker + "\n        sudo systemd-run")
                                 .replace("exec sudo bash", "echo " + marker + "\n    exec sudo bash"))
                run_git(remote, "commit", "-am", marker)
                target = run_git(remote, "rev-parse", "HEAD")
                self.trace.write_text("")
                output = self.invoke(mode)
                self.assertEqual(output.count(marker), 1)
                trace = self.trace.read_text()
                self.assertEqual(trace.count(" fetch --no-tags "), 1)
                self.assertEqual(trace.count("git merge --ff-only"), 1)
                self.assertEqual(trace.count("--deploy " + target), 1)
                self.assertEqual("systemd-run" in trace, mode == "--background")
                self.assertEqual(run_git(work, "rev-parse", "HEAD"), target)

    def test_after_sync_rejects_wrong_target_or_mode(self):
        self.invoke("--after-sync", "--update", "f" * 40, rc=1)
        self.invoke("--after-sync", "--clean", "0" * 39 + "1", rc=2)
        self.assertNotIn("sudo", self.trace.read_text())
        self.assertNotIn(" fetch ", self.trace.read_text())

    def test_background_with_clean_service_environment(self):
        # Model a system manager that rejects name-only environment entries.
        self.stub("sudo", """
if [[ "$1" == --preserve-env=* ]]; then shift; fi
exec "$@"
""")
        self.stub("systemd-run", """
while [[ "$1" == --* ]]; do
    case "$1" in
        --setenv=*=*) ;;
        --setenv=*) echo 'Invalid environment block.' >&2; exit 1 ;;
    esac
    shift
done
exec env -i PATH="$PATH" TRACE="$TRACE" "$@"
""")
        (self.here / "update.sh").write_text("""
[[ "$MP_BUILD_PROXY" == http://proxy:8000 ]] || exit 23
echo PROXY_RESTORED
""")
        (self.root / "proxy").write_text("http://proxy:8000\n")
        self.env.pop("MP_BUILD_PROXY")
        output = self.invoke("--background")
        self.assertIn("PROXY_RESTORED", output)
        self.assertIn("UPDATE_SUCCESS", output)
        for line in self.trace.read_text().splitlines():
            if "systemd-run" in line:
                self.assertNotIn("--setenv", line)
                self.assertNotIn("proxy:8000", line)

    def test_invalid_saved_proxy_stops_deploy_before_cleanup(self):
        (self.root / "proxy").write_text("invalid\n")
        self.invoke("--deploy", "0" * 39 + "1", rc=2)
        self.assertNotIn("docker ", self.trace.read_text())

    def test_interrupted_download_and_stale_scratch(self):
        (self.root / "proxy").write_text("http://proxy:8000\n")
        (self.here / "update.sh").write_text('touch "$TMPDIR/part" "$TMPDIR/image.tar"\nexit 130\n')
        self.invoke("--deploy", "0" * 39 + "1", rc=130)
        scratch = self.root / "scratch"
        self.assertEqual(list(scratch.iterdir()), [])
        stale = scratch / "run-abcdefgh"
        stale.mkdir()
        (stale / "image.tar").touch()
        keep = scratch / "unrelated"
        keep.mkdir()
        (scratch / "run-12345678").symlink_to(keep)
        self.invoke("--control", "--clean")
        self.assertFalse(stale.exists())
        self.assertTrue(keep.is_dir())
        self.assertTrue((scratch / "run-12345678").is_symlink())

    def test_only_unused_unreferenced_mp_images_are_removed(self):
        ids = ["sha256:" + letter * 64 for letter in "abcdef"]
        self.env["IMAGES"] = "\n".join(ids)
        self.env["REV"] = "a" * 40
        self.stub("docker", """
case "$*" in
    "info "*) echo /tmp ;;
    "image ls "*) echo "$IMAGES" ;;
    "ps "*ancestor=sha256:bb*) echo stopped_container ;;
    "image inspect "*sha256:cc*) echo "1 0 $REV $REV" ;;
    "image inspect "*sha256:dd*) echo "0 1 $REV $REV" ;;
    "image inspect "*sha256:ee*) echo "0 0 $REV <no value>" ;;
    "image inspect "*sha256:*) echo "0 0 $REV $REV" ;;
esac
""")
        output = self.invoke("--control", "--clean")
        calls = self.trace.read_text().splitlines()
        self.assertEqual([c for c in calls if c.startswith("docker image rm")],
                         ["docker image rm --no-prune " + ids[i] for i in (0, 5)])
        self.assertIn("OLD_MEDIA_REMOVED_COUNT=2", output)
        self.assertIn("docker ps -aq --filter ancestor=" + ids[1], calls)
        self.assertTrue(any("dangling=true" in c and "label=org.moviepilot.cloudsubscribe.revision" in c
                            for c in calls))

    def test_fail_closed_if_container_inventory_is_unavailable(self):
        self.stub("docker", """
case "$*" in
    "info "*) echo /tmp ;;
    "image ls "*) printf 'sha256:%064d\\n' 1 ;;
    "ps "*) exit 1 ;;
esac
""")
        self.invoke("--control", "--clean", rc=1)
        self.assertNotIn("image rm", self.trace.read_text())

    def test_retire_previous_base_only_after_verified_migration(self):
        self.env.update(OLD="sha256:8d8381e23d06" + "0" * 52, ACTIVE="sha256:" + "9" * 64,
                        KEY="b" * 64)
        self.stub("docker", """
case "$*" in
    "info "*) echo /tmp ;;
    "image inspect "*":base") echo "$OLD" ;;
    "image inspect "*":media") echo "$ACTIVE" ;;
    "image inspect "*":media-previous") echo previous ;;
    "image inspect "*":runtime") echo "${RUNTIME_KEY:-$KEY}" ;;
    "image inspect "*"$ACTIVE") echo "$KEY" ;;
    "ps -q "*) echo "$HEALTHY" ;;
    "ps -aq "*) echo "$OLD_CONTAINER" ;;
esac
""")
        for healthy, reference, runtime, retire in (
            ("", "", "", False), ("running", "stopped", "", False),
            ("running", "", "different", False), ("running", "", "", True)
        ):
            self.trace.write_text("")
            self.env.update(HEALTHY=healthy, OLD_CONTAINER=reference, RUNTIME_KEY=runtime)
            self.invoke("--control", "--clean")
            removals = [line for line in self.trace.read_text().splitlines() if line.startswith("docker image rm")]
            self.assertEqual(removals, ["docker image rm --no-prune moviepilot-local:base"] if retire else [])

    def test_disk_single_mount(self):
        self.invoke("--control", "--disk")
        # Both paths on the same test filesystem should produce one df row.
        if os.stat("/").st_dev == os.stat("/tmp").st_dev:
            self.assertIn("df -h /", self.trace.read_text().splitlines())

    def test_clean_without_update(self):
        self.invoke("--clean")
        self.assertNotIn("git ", self.trace.read_text())
        self.invoke("--control", "--clean")
        calls = self.trace.read_text()
        self.assertIn("builder prune -af", calls)
        for blocked in ("volume prune", "system prune", "compose", "image rm"):
            self.assertNotIn(blocked, calls)
        self.assertIn("EXIT=0", self.invoke("--control", "--status"))
        self.env["FAIL"] = "17"
        self.invoke("--control", "--clean", rc=17)
        logs = self.invoke("--control", "--logs")
        self.assertIn("EXIT=17", logs)
        self.assertNotIn("192.0.2.1", logs)
        self.assertNotIn("example.test", logs)

    def test_rollback_restores_current_on_failure(self):
        (self.here / "lan_binding.py").write_text("print('127.0.0.1')")
        check = self.here / "deployment_check.py"
        check.write_text("raise SystemExit(1)")
        self.invoke("--control", "--rollback", rc=1)
        calls = self.trace.read_text()
        self.assertIn("tag previous moviepilot-local:media", calls)
        self.assertIn("tag current moviepilot-local:media\n", calls)
        self.assertEqual(calls.count("up -d --no-deps moviepilot"), 2)
        check.write_text("raise SystemExit(0)")
        self.invoke("--control", "--rollback")
        self.assertIn("tag current moviepilot-local:media-previous", self.trace.read_text())


if __name__ == "__main__":
    unittest.main()
