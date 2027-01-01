import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from workspace_manager import WorkspaceManager, summarize_csv


class CsvSummaryTest(unittest.TestCase):
    def test_summarize_csv(self):
        text = chr(10).join(["a,b,name", "1,10,x", "2,,y", ",30,z"])
        summary = summarize_csv(text)
        self.assertEqual(summary["totalRows"], 3)
        self.assertEqual(summary["columnCount"], 3)
        cols = {c["name"]: c for c in summary["columns"]}
        self.assertEqual(cols["a"]["nullCount"], 1)
        self.assertEqual(cols["a"]["min"], 1.0)
        self.assertEqual(cols["a"]["max"], 2.0)
        self.assertEqual(cols["b"]["nullCount"], 1)
        self.assertIsNone(cols["name"]["min"])

    def test_read_file_includes_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "data.csv"), "w", encoding="utf-8") as f:
                f.write(chr(10).join(["x,y", "1,2", "3,4"]))
            result = WorkspaceManager(tmp).read_file("data.csv")
            self.assertEqual(result["csvSummary"]["totalRows"], 2)
            self.assertFalse(result["truncated"])


if __name__ == "__main__":
    unittest.main()
