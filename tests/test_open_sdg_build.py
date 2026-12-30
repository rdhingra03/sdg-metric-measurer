"""Checks for the registry parser and the Open SDG build helpers."""

import csv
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

    def test_not_available_code_is_not_published_as_a_value(self):
        skipped = Counter()
        rows = build.archive_rows("1.5.1", [], skipped)
        self.assertEqual({"1"}, {r["Value"] for r in rows})
        self.assertTrue(skipped["marked not available (archive)"])

    def test_conflicting_duplicates_are_withheld(self):
        skipped = Counter()
        rows = [build.row(2020, "s", "1"), build.row(2020, "s", "2"), build.row(2021, "s", "3"), build.row(2021, "s", "3.0")]
        self.assertEqual([2021], [r["Year"] for r in build.deduplicate(rows, skipped)])
        self.assertEqual(2, skipped["conflicting duplicates"])



class SourceChoiceTests(unittest.TestCase):
    def test_new_source_must_agree_with_history_and_be_no_older(self):
        latest = {build.FEDERAL: 2025, build.ALTERNATIVE: 2024, build.ARCHIVE: 2023}
        self.assertEqual(build.FEDERAL, build.select(latest, {}))
        differs = {build.FEDERAL: {"usable": False}}
        self.assertEqual(build.ALTERNATIVE, build.select(latest, differs))
        differs[build.ALTERNATIVE] = {"usable": False}
        self.assertEqual(build.ARCHIVE, build.select(latest, differs))
        self.assertEqual(build.ARCHIVE, build.select({build.FEDERAL: 2022, build.ARCHIVE: 2023}, {}))
        self.assertIsNone(build.select({}, {}))

    def test_comparison_allows_rounding_but_not_unit_changes(self):
        from sdg_pipeline.connectors import compare

        self.assertEqual((2, 2), compare({2020: 6.357, 2021: 0.5429}, {2020: "6.4", 2021: "0.544"}))
        self.assertEqual((0, 1), compare({2020: 0.2}, {2020: "229"}))

    def test_failed_download_is_not_treated_as_data(self):
        spec = {"indicator": "9.9.9", "role": "primary", "kind": "worldbank", "codes": ["NO.SUCH"],
                "calc": "value", "history": {}, "label": "x", "unit": "x"}
        rows, results = build.connector_rows("9.9.9", [spec], [])
        self.assertEqual([], rows)
        self.assertFalse(results[build.FEDERAL]["usable"])


class OpenSdgOutputTests(unittest.TestCase):
    """The committed open_sdg/ folder follows the Open SDG file layout."""

    def test_every_indicator_has_metadata_and_configuration(self):
        for record in read_framework(ROOT / "source_data" / "un_framework" / "framework.xlsx"):
            stem = record["indicator_id"].replace(".", "-")
            for folder in ("meta", "indicator-config"):
                self.assertTrue((ROOT / "open_sdg" / folder / f"{stem}.yml").exists(), (folder, stem))

    def test_data_files_start_with_year_and_end_with_value(self):
        for path in (ROOT / "open_sdg" / "data").glob("indicator_*.csv"):
            header = next(csv.reader(path.read_text(encoding="utf-8").splitlines()))
            self.assertEqual(("Year", "Value"), (header[0], header[-1]), path.name)


if __name__ == "__main__":
    unittest.main()
