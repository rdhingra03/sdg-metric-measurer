"""Checks for the registry parser and the Open SDG build helpers."""

import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_open_sdg as build  # noqa: E402
from sdg_pipeline.registry import read_framework  # noqa: E402


class FrameworkTests(unittest.TestCase):
    def test_saved_framework_lists_every_indicator_once(self):
        records = read_framework(ROOT / "source_data" / "un_framework" / "framework.xlsx")
        identifiers = [record["indicator_id"] for record in records]
        self.assertEqual(251, len(identifiers))
        self.assertEqual(len(identifiers), len(set(identifiers)))


class BuildHelperTests(unittest.TestCase):
    def test_non_finite_and_bounded_values_are_not_numbers(self):
        for text in ("NaN", "<2.5", "", "Infinity"):
            self.assertIsNone(build.number(text))
        self.assertEqual("12.5", build.number(" 12.5 "))

    def test_archive_placeholder_is_not_published(self):
        sources, skipped = [], Counter()
        self.assertEqual([], build.archive_rows("1.1.1", sources, skipped))
        self.assertEqual([], sources)

    def test_conflicting_duplicates_are_withheld(self):
        skipped = Counter()
        rows = [build.row(2020, "s", "1"), build.row(2020, "s", "2"), build.row(2021, "s", "3"), build.row(2021, "s", "3.0")]
        self.assertEqual([2021], [r["Year"] for r in build.deduplicate(rows, skipped)])
        self.assertEqual(2, skipped["conflicting duplicates"])


if __name__ == "__main__":
    unittest.main()
