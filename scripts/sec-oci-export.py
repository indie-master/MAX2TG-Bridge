"""Export docker-save to OCI without changing the tested image config bytes."""
import gzip
import hashlib
import json
import sys
import tarfile
from pathlib import Path


def digest_bytes(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def export(archive_path, destination, expected_image_id):
    root = Path(destination)
    root.mkdir(exist_ok=False)
    blobs = root / "blobs/sha256"
    blobs.mkdir(parents=True)

    def descriptor(data, media_type):
        digest = digest_bytes(data)
        (blobs / digest[7:]).write_bytes(data)
        return {"mediaType": media_type, "digest": digest, "size": len(data)}

    def json_bytes(value):
        return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()

    with tarfile.open(archive_path, "r:*") as archive:
        members = archive.getmembers()
        by_name = {}
        for member in members:
            if member.name in by_name:
                raise ValueError("Duplicate Docker archive member: " + member.name)
            by_name[member.name] = member

        def get(name):
            member = by_name.get(name)
            if member is None or not member.isfile():
                raise ValueError("Invalid Docker archive member: " + name)
            return archive.extractfile(member)

        with get("manifest.json") as source:
            entries = json.load(source)
        if len(entries) != 1:
            raise ValueError("Expected one image in Docker archive")
        entry = entries[0]
        with get(entry["Config"]) as source:
            config_bytes = source.read()
        if digest_bytes(config_bytes) != expected_image_id:
            raise ValueError("Docker archive config digest is not the tested image ID")
        config = json.loads(config_bytes)
        diff_ids = config["rootfs"]["diff_ids"]
        if not diff_ids or len(diff_ids) != len(entry["Layers"]):
            raise ValueError("Docker archive layer count mismatch")
        config_desc = descriptor(config_bytes, "application/vnd.oci.image.config.v1+json")

        layers = []
        for n, (name, diff_id) in enumerate(zip(entry["Layers"], diff_ids)):
            temporary = blobs / ("layer-" + str(n) + ".tmp")
            uncompressed = hashlib.sha256()
            with get(name) as raw:
                is_gzip = raw.read(2) == b"\x1f\x8b"
                raw.seek(0)
                data = gzip.GzipFile(fileobj=raw) if is_gzip else raw
                try:
                    with temporary.open("wb") as file, gzip.GzipFile(
                            filename="", mode="wb", fileobj=file, mtime=0, compresslevel=6) as compressed:
                        while chunk := data.read(1024 * 1024):
                            uncompressed.update(chunk)
                            compressed.write(chunk)
                finally:
                    if is_gzip:
                        data.close()
            if "sha256:" + uncompressed.hexdigest() != diff_id:
                raise ValueError("Docker archive layer does not match config diff ID")
            with temporary.open("rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
            size = temporary.stat().st_size
            temporary.replace(blobs / digest)
            layers.append({"mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
                           "digest": "sha256:" + digest, "size": size})
    manifest_type = "application/vnd.oci.image.manifest.v1+json"
    manifest = descriptor(json_bytes({"schemaVersion": 2, "mediaType": manifest_type,
                                      "config": config_desc, "layers": layers}), manifest_type)
    manifest["annotations"] = {"org.opencontainers.image.ref.name": "verified"}
    manifest["platform"] = {"os": config["os"], "architecture": config["architecture"]}
    (root / "index.json").write_bytes(json_bytes({"schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json", "manifests": [manifest]}))
    (root / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}\n')


if __name__ == "__main__":
    export(sys.argv[1], sys.argv[2], sys.argv[3])
