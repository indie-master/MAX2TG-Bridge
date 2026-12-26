"""Small offline negative tests; no Docker daemon or registry required."""
import gzip
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("verify", Path(__file__).with_name("sec-oci-verify.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class OCIIdentityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "blobs/sha256").mkdir(parents=True)
        (self.root / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')
        content = b"synthetic test layer"
        self.layer = self.blob(gzip.compress(content), "application/vnd.oci.image.layer.v1.tar+gzip")
        self.config = self.blob(json.dumps({"os": "linux", "architecture": "amd64",
            "rootfs": {"diff_ids": ["sha256:" + hashlib.sha256(content).hexdigest()]}}).encode(),
            "application/vnd.oci.image.config.v1+json")
        self.write_manifest(self.layer)

    def blob(self, content, media):
        digest = hashlib.sha256(content).hexdigest()
        (self.root / "blobs/sha256" / digest).write_bytes(content)
        return {"digest": "sha256:" + digest, "size": len(content), "mediaType": media}

    def write_manifest(self, layer):
        self.manifest = self.blob(json.dumps({"schemaVersion": 2, "config": self.config,
            "layers": [layer]}).encode(), "application/vnd.oci.image.manifest.v1+json")
        (self.root / "index.json").write_text(json.dumps({"schemaVersion": 2, "manifests": [self.manifest]}))

    def test_exact(self):
        self.assertEqual(mod.verify(self.root, self.config["digest"])["manifest_digest"], self.manifest["digest"])

    def test_wrong_config(self):
        with self.assertRaises(ValueError):
            mod.verify(self.root, "sha256:" + "0" * 64)

    def test_tampered_blob(self):
        (self.root / "blobs/sha256" / self.layer["digest"][7:]).write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            mod.verify(self.root, self.config["digest"])

    def test_replaced_layer_valid_hash_wrong_rootfs(self):
        wrong = self.blob(gzip.compress(b"different layer"), self.layer["mediaType"])
        self.write_manifest(wrong)
        with self.assertRaises(ValueError):
            mod.verify(self.root, self.config["digest"])

    def test_multiple_manifests(self):
        (self.root / "index.json").write_text(json.dumps({"schemaVersion": 2,
            "manifests": [self.manifest, self.manifest]}))
        with self.assertRaises(ValueError):
            mod.verify(self.root, self.config["digest"])


if __name__ == "__main__":
    unittest.main()
