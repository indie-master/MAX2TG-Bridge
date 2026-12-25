"""Preserve every raw source finding and record native compilation evidence."""
import collections
import json
import sys
from pathlib import Path


def main():
    root = Path(sys.argv[1])
    review = json.loads(Path("security/alpine/ffmpeg-source-review.json").read_text())
    findings = json.loads((root / "ffmpeg-source-findings.json").read_text())
    alpine = root / "alpine"
    objects = set((alpine / "ffmpeg-source/compiled-objects.txt").read_text().splitlines())
    if not objects or not isinstance(findings, list):
        raise ValueError("Missing compiled objects or invalid FFmpeg source report")
    identity = json.loads((alpine / "oci-identity.json").read_text())
    result = []
    for finding in findings:
        cve = finding["VulnerabilityID"]
        item = review.get(cve, {})
        obj = item.get("object")
        status = "REVIEW_REQUIRED"
        if obj:
            status = "OBJECT_PRESENT_REVIEW" if "./" + obj in objects else "OBJECT_NOT_BUILT_REVIEW"
        result.append({"id": cve, "severity": finding["Severity"], "object": obj,
                       "status": status, "review": item.get("review", "New finding; unclassified"),
                       "reference": item.get("reference", finding.get("PrimaryURL")),
                       "gate": "BLOCKING"})
    report = {"manifest_digest": identity["manifest_digest"], "image_id": identity["image_id"],
              "source_candidates": len(result), "counts": dict(collections.Counter(
                  item["status"] for item in result)), "findings": result,
              "policy": "Every finding remains blocking; no VEX assertion, suppression, or inferred fix."}
    (root / "ffmpeg-triage.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "findings"}, indent=2))
    if result:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
