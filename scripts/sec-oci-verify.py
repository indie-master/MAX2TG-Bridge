"""Verify every descriptor of the single-platform OCI candidate before/after scan."""
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path


def verify(layout, image_id):
    root = Path(layout)
    if json.loads((root / "oci-layout").read_text())["imageLayoutVersion"] != "1.0.0":
        raise ValueError("Unsupported OCI layout")
    index = json.loads((root / "index.json").read_text())
    if index["schemaVersion"] != 2 or len(index["manifests"]) != 1:
        raise ValueError("Expected exactly one native image manifest")

    def blob(descriptor):
        digest = descriptor["digest"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("Invalid descriptor digest")
        path = root / "blobs" / "sha256" / digest.split(":")[1]
        if path.is_symlink() or not path.is_file() or path.stat().st_size != descriptor["size"]:
            raise ValueError("Invalid descriptor blob: " + digest)
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if "sha256:" + actual != digest:
            raise ValueError("Descriptor digest mismatch: " + digest)
        return path

    manifest_desc = index["manifests"][0]
    manifest = json.loads(blob(manifest_desc).read_text())
    if manifest_desc["mediaType"] != "application/vnd.oci.image.manifest.v1+json" or manifest["schemaVersion"] != 2:
        raise ValueError("Expected OCI image manifest")
    config_desc = manifest["config"]
    config = json.loads(blob(config_desc).read_text())
    if config_desc["digest"] != image_id or config["os"] != "linux":
        raise ValueError("OCI config does not match tested local image")
    if config["architecture"] not in ("amd64", "arm64"):
        raise ValueError("Unexpected image architecture")
    layers = manifest["layers"]
    if not layers or len(layers) != len(config["rootfs"]["diff_ids"]):
        raise ValueError("Incomplete root filesystem")
    for descriptor, diff_id in zip(layers, config["rootfs"]["diff_ids"]):
        path = blob(descriptor)
        media_type = descriptor["mediaType"]
        if media_type == "application/vnd.oci.image.layer.v1.tar+gzip":
            opener = gzip.open
        elif media_type == "application/vnd.oci.image.layer.v1.tar":
            opener = open
        else:
            raise ValueError("Unsupported OCI layer media type")
        with opener(path, "rb") as stream:
            if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != diff_id:
                raise ValueError("Uncompressed layer does not match tested rootfs")
    return {
        "manifest_digest": manifest_desc["digest"],
        "image_id": image_id,
        "architecture": config["architecture"],
        "layer_digests": [layer["digest"] for layer in layers],
        "diff_ids": config["rootfs"]["diff_ids"],
    }


if __name__ == "__main__":
    print(json.dumps(verify(sys.argv[1], sys.argv[2]), indent=2, sort_keys=True))
