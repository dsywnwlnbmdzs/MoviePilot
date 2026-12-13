"""CloudSubscribe federation entry cache keys for local image rebuilds."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app.runtime.extensions.plugin.projection import PluginProjection


class CloudSubscribeEntryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.entry = root / "cloudsubscribe/dist/assets/remoteEntry.js"
        self.entry.parent.mkdir(parents=True)
        self.entry.write_text('import("./Config-old.js")', encoding="utf-8")
        self.plugin = SimpleNamespace(plugin_name="CloudSubscribe", plugin_version="1.7.15")
        self.projection = PluginProjection(
            {},
            remote_entry_factory=lambda pid, dist: f"/plugin/file/{pid.lower()}/{dist}/remoteEntry.js",
            plugins_root=root,
        )
        env = patch.dict(os.environ, {"MP_HARDENED": "1"})
        env.start()
        self.addCleanup(env.stop)

    def descriptor(self, pid="CloudSubscribe"):
        return self.projection._remote_descriptor(pid, self.plugin, "dist/assets")

    def test_same_version_different_chunk(self):
        first = self.descriptor()
        self.assertEqual(self.descriptor(), first)
        self.entry.write_text('import("./Config-new.js")', encoding="utf-8")
        second = self.descriptor()
        self.assertNotEqual(first["url"], second["url"])
        self.assertEqual(parse_qs(urlsplit(second["url"]).query),
                         {"v": ["1.7.15"], "build": [second["bundle_hash"]]})

    def test_missing_entry_preserves_version(self):
        self.entry.unlink()
        self.assertEqual(self.descriptor()["url"], "/plugin/file/cloudsubscribe/dist/assets/remoteEntry.js?v=1.7.15")

    def test_standard_mode_preserves_contract(self):
        os.environ["MP_HARDENED"] = "0"
        result = self.descriptor()
        self.assertIn("bundle_hash", result)
        self.assertEqual(urlsplit(result["url"]).query, "v=1.7.15")

    def test_other_plugin_unchanged(self):
        self.entry.parents[2].rename(self.entry.parents[3] / "another")
        result = self.descriptor("Another")
        self.assertIn("bundle_hash", result)
        self.assertEqual(urlsplit(result["url"]).query, "v=1.7.15")

    def test_source_instance_uses_source_digest(self):
        self.plugin.plugin_source_id = "CloudSubscribe"
        result = self.descriptor("Instance")
        self.assertEqual(parse_qs(urlsplit(result["url"]).query)["build"], [result["bundle_hash"]])

    def test_unversioned_entry(self):
        self.plugin.plugin_version = ""
        result = self.descriptor()
        self.assertEqual(urlsplit(result["url"]).query, "build=" + result["bundle_hash"])
