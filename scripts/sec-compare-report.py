"""Compare complete reports without hiding custom FFmpeg vulnerabilities."""
import collections
import hashlib
import json
import sys
from pathlib import Path


def load(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def findings(report):
    return [v for result in report["Results"] for v in result.get("Vulnerabilities") or []]


def summary(rows):
    pairs = {(v["VulnerabilityID"], v["PkgName"], v["InstalledVersion"]): v["Severity"] for v in rows}
    ids = {v["VulnerabilityID"] for v in rows}
    return {"pairs": len(pairs), "unique_ids": len(ids),
            "pairs_by_severity": dict(collections.Counter(pairs.values()))}


def main():
    root = Path(sys.argv[1])
    deb, alp = root / "debian", root / "alpine"
    d = findings(load(deb / "image-vuln.json"))
    a = findings(load(alp / "image-vuln.json"))
    # The binary is compiled from identical patched upstream source. Alpine's
    # apk database cannot determine Debian-specific FFmpeg advisories.
    # Preserve the Debian scanner findings as a conservative additional set,
    # even if Alpine's local-package scan does not recognize this pkgname.
    source = "ffmpeg_7.1.6"
    for filename in (source + ".orig.tar.xz", source + "-0+deb13u1.debian.tar.xz",
                     source + "-0+deb13u1.dsc"):
        if sha(deb / "ffmpeg-source" / filename) != sha(alp / "ffmpeg-source" / filename):
            raise RuntimeError(f"Different FFmpeg corresponding source: {filename}")
    ff = [v for v in d if v["PkgName"] in ("max2tg-ffmpeg-minimal", "ffmpeg")]
    (root / "ffmpeg-source-findings.json").write_text(json.dumps(ff, indent=2))
    result = {"debian_raw": summary(d), "alpine_raw": summary(a),
              "ffmpeg_debian_source_reference": summary(ff),
              "alpine_union_unique_ids": len({v["VulnerabilityID"] for v in a + ff}),
              "alpine_union_high_critical package pairs": summary(a + ff)["pairs_by_severity"],
              "python_inventory_equal": (deb / "resolved.txt").read_text().lower() == (alp / "resolved.txt").read_text().lower(),
              "benchmarks": {}}
    for path in (deb, alp):
        image = load(path / "image-inspect.json")[0]
        if (path / "image-id.txt").read_text().strip() != image["Id"]:
            raise RuntimeError("Image identity mismatch")
        result["benchmarks"][path.name] = {"image_size_bytes": image["Size"], **load(path / "benchmark.json")}
        # Ensure missing reports and failed checks remain explicit.
        result[path.name + "_exit_codes"] = {name: int((path / (name + ".exit")).read_text())
                                                for name in ("test", "build", "benchmark", "python", "trivy")}
    (root / "comparison.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    # Extra cross-source audit is fail-closed; no CVE exclusions.
    if ff or any(result[k][n] != 0 for k in ("debian_exit_codes", "alpine_exit_codes") for n in result[k]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
