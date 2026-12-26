"""Fail-closed source-classification tests."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("triage", Path(__file__).with_name("sec-triage.py"))
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)


class TriageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name)

    def test_vorbis_requires_both_disabled(self):
        cve = "CVE-2026-125224"
        item = {"object": "libavcodec/vorbis_parser.o"}
        objects = {"./libavcodec/vorbis_parser.o"}
        config = {"CONFIG_VORBIS_PARSER": "0", "CONFIG_VORBIS_DECODER": "0"}
        self.assertEqual(triage.classify(cve, item, objects, config, self.source)[0],
                         "AFFECTED_COMPONENT_DISABLED")
        config["CONFIG_VORBIS_PARSER"] = "1"
        self.assertEqual(triage.classify(cve, item, objects, config, self.source)[0],
                         "REVIEW_REQUIRED")

    def test_missing_macro_and_patch_stay_unreviewed(self):
        self.assertEqual(triage.classify("CVE-2026-125263", {}, set(), {}, self.source)[0],
                         "REVIEW_REQUIRED")
        self.assertEqual(triage.classify("CVE-2026-151033", {"object": "x.o"}, {"./x.o"},
                                         {}, self.source)[0], "REVIEW_REQUIRED")

    def test_unknown_finding_stays_unreviewed(self):
        self.assertEqual(triage.classify("CVE-2099-1", {}, set(), {}, self.source)[0],
                         "REVIEW_REQUIRED")


if __name__ == "__main__":
    unittest.main()
