"""Test real docker-save archive parsing, including exact config preservation."""
import gzip
import hashlib
import importlib.util
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


export = load("sec-oci-export").export
verify = load("sec-oci-verify").verify


class OCIExportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = json.dumps({"architecture": "amd64", "os": "linux",
            "rootfs": {"diff_ids": ["sha256:" + hashlib.sha256(b"layer").hexdigest()]}},
            indent=2).encode()
        self.id = "sha256:" + hashlib.sha256(self.config).hexdigest()

    def archive(self, layer, duplicate=False):
        path = self.root / "docker.tar"
        with tarfile.open(path, "w") as tar:
            entries = [("manifest.json", json.dumps([{"Config": "config.json",
                "Layers": ["layer.tar"]}]).encode()), ("config.json", self.config),
                ("layer.tar", layer)]
            if duplicate:
                entries.append(("config.json", self.config))
            for name, body in entries:
                member = tarfile.TarInfo(name)
                member.size = len(body)
                tar.addfile(member, io.BytesIO(body))
        return path

    def test_exact_uncompressed(self):
        root = self.root / "oci"
        export(self.archive(b"layer"), root, self.id)
        self.assertEqual((root / "blobs/sha256" / self.id[7:]).read_bytes(), self.config)
        self.assertEqual(verify(root, self.id)["image_id"], self.id)

    def test_exact_gzip(self):
        root = self.root / "oci"
        export(self.archive(gzip.compress(b"layer")), root, self.id)
        self.assertEqual(verify(root, self.id)["image_id"], self.id)

    def test_wrong_config(self):
        with self.assertRaises(ValueError):
            export(self.archive(b"layer"), self.root / "oci", "sha256:" + "0" * 64)

    def test_wrong_layer(self):
        with self.assertRaises(ValueError):
            export(self.archive(b"wrong"), self.root / "oci", self.id)

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            export(self.archive(b"layer", duplicate=True), self.root / "oci", self.id)


if __name__ == "__main__":
    unittest.main()
