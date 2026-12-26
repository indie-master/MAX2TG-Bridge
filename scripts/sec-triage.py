"""Classify every inherited finding; preserve raw reports and fail closed."""
import collections
import hashlib
import json
import re
import sys
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def classify(cve, item, objects, config, source):
    obj = item.get("object")
    present = obj and "./" + obj in objects
    disabled = {
        "CVE-2026-125224": ("CONFIG_VORBIS_PARSER", "CONFIG_VORBIS_DECODER"),
        "CVE-2026-125263": ("CONFIG_LIBLCEVC_DEC",),
        "CVE-2026-156395": ("CONFIG_VULKAN", "CONFIG_SCALE_VULKAN_FILTER"),
    }
    if cve in disabled:
        macros = disabled[cve]
        if all(config.get(macro) == "0" for macro in macros):
            return "AFFECTED_COMPONENT_DISABLED", {macro: 0 for macro in macros}
        return "REVIEW_REQUIRED", {macro: config.get(macro) for macro in macros}
    patches = {
        "CVE-2026-151033": "17052a73dcacdcb0dca51ae627a75c34c2e5193ffdca669beb9d44b09a618b2d",
        "CVE-2026-38350": "2e0e18be87b0518daed3388ef0f6136e6cc884255e8a5427de74377410382607",
    }
    if cve in patches:
        patch = source / ("ffmpeg-" + cve.lower() + ".patch")
        if not present or not patch.is_file() or digest(patch) != patches[cve]:
            return "REVIEW_REQUIRED", {}
        evidence = {"patch_sha256": patches[cve]}
        if cve == "CVE-2026-151033":
            test = source / "hflip-regression.txt"
            if test.is_file() and test.read_text().strip() == "PASS: odd-width Bayer hflip (1 and 3 pixels)":
                evidence["native_regression"] = test.read_text().strip()
                return "BACKPORT_NATIVE_REGRESSION_PASS", evidence
        return "BACKPORT_PRESENT_DIRECT_REGRESSION_PENDING", evidence
    if cve in ("CVE-2026-137076", "CVE-2026-150646"):
        # The CLI consumes a single input per process and the scaler options
        # are controlled by the app. These are mitigations, not source fixes.
        return "APPLICATION_MITIGATION_SOURCE_UNRESOLVED", {}
    if obj:
        return ("OBJECT_PRESENT_REVIEW" if present else "OBJECT_NOT_BUILT_REVIEW"), {}
    return "REVIEW_REQUIRED", {}


def main():
    root = Path(sys.argv[1])
    review_path = Path("security/alpine/ffmpeg-source-review.json")
    findings_path = root / "ffmpeg-source-findings.json"
    review = json.loads(review_path.read_text())
    findings = json.loads(findings_path.read_text())
    alpine = root / "alpine"
    source = alpine / "ffmpeg-source"
    objects = set((source / "compiled-objects.txt").read_text().splitlines())
    config = dict(re.findall(r"^#define (CONFIG_\w+) ([01])$", "\n".join(
        (source / f).read_text() for f in ("config.h", "config_components.h")), re.M))
    if not objects or not config or not isinstance(findings, list):
        raise ValueError("Missing compiled objects, component config or invalid FFmpeg source report")
    identity = json.loads((alpine / "oci-identity.json").read_text())
    result = []
    for finding in findings:
        cve = finding["VulnerabilityID"]
        item = review.get(cve, {})
        status, evidence = classify(cve, item, objects, config, source)
        result.append({"id": cve, "severity": finding["Severity"], "object": item.get("object"),
                       "status": status, "evidence": evidence,
                       "review": item.get("review", "New finding; unclassified"),
                       "reference": item.get("reference", finding.get("PrimaryURL")),
                       "gate": "BLOCKING"})
    report = {"manifest_digest": identity["manifest_digest"], "image_id": identity["image_id"],
              "architecture": identity["architecture"],
              "source_findings_sha256": digest(findings_path),
              "review_sha256": digest(review_path),
              "source_candidates": len(result), "counts": dict(collections.Counter(
                  item["status"] for item in result)), "findings": result,
              "policy": "Every finding remains blocking; no VEX assertion, scanner suppression, or inferred fix."}
    (root / "ffmpeg-triage.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "findings"}, indent=2))
    if result:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
