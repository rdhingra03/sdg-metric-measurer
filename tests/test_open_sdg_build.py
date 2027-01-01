"""Checks for the registry parser and the Open SDG build helpers."""

import csv
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_open_sdg as build  # noqa: E402
from sdg_pipeline import browser, connectors, earthdata, federal, identity, series, surveys, tables  # noqa: E402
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

    def test_breakdown_values_have_no_surrounding_space(self):
        item = build.row(2020, "s", "1", dimensions={"Group": " Zoonotic events ", "Sex": "  "})
        self.assertEqual(item["dims"], {"Group": "Zoonotic events"})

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


class EiaBrowserTests(unittest.TestCase):
    def test_json_is_read_from_the_rendered_page(self):
        page = '<html><body><pre>{"response": {"data": [{"v": "a &lt; b"}]}}</pre></body></html>'
        self.assertEqual(browser.parse_page(page)["response"]["data"][0]["v"], "a < b")

    def test_a_refusal_page_is_not_data(self):
        with self.assertRaises(ValueError):
            browser.parse_page("<html><body>Access Denied</body></html>")

    def test_saved_eia_file_holds_rows_only(self):
        reply = {"request": {"params": {"api_key": "secret"}},
                 "response": {"data": [{"msn": "A", "period": "2024", "value": "1"}]}}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with mock.patch.object(connectors, "get_json", return_value=reply), \
                    mock.patch.dict("os.environ", {"EIA_API_KEY": "secret"}):
                connectors.fetch_eia(["A"], root)
            for path in (root / "eia").iterdir():
                self.assertNotIn(b"secret", path.read_bytes())
            spec = {"kind": "eia", "codes": ["A"], "calc": "value"}
            self.assertEqual(connectors.compute(spec, root), {2024: 1.0})


class TableSourceTests(unittest.TestCase):
    def test_first_block_keeps_the_revised_year_and_stops_at_the_next_group(self):
        rows = [{"A": "All Races"}, {"A": "2024 (2)", "D": "10.7"}, {"A": "2017 (4)", "D": "12.3"},
                {"A": "2017", "D": "12.9"}, {"A": "White Alone"}, {"A": "2016", "D": "1.0"}]
        self.assertEqual(tables.first_block(rows, "D"), {2024: 10.7, 2017: 12.3})

    def test_new_naep_years_are_found_without_editing_the_list(self):
        def reply(url):
            year = url.rsplit("Year=", 1)[1]
            if year == "2025":
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, None)
            return json.dumps({"result": [{"year": int(year), "varValue": "1", "value": 40}]}).encode()

        with mock.patch.object(tables, "download", side_effect=reply), \
                mock.patch.object(tables, "NAEP_YEARS", "2024"), \
                mock.patch.object(tables, "date") as today:
            today.today.return_value.year = 2026
            rows = tables._later_naep_rows("reading", "4", "TOTAL")
        self.assertEqual([r["year"] for r in rows], [2026])

    def test_suppressed_naep_years_are_dropped(self):
        rows = [{"variable": "TOTAL", "year": 2002, "group": "1", "below_basic": -899},
                {"variable": "TOTAL", "year": 2022, "group": "1", "below_basic": 37.4}]
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "naep").mkdir()
            (Path(folder) / "naep" / "reading_4.json").write_text(json.dumps(rows), encoding="utf-8")
            spec = {"kind": "naep", "codes": ["reading", "4", "TOTAL", "1"], "calc": "value"}
            self.assertEqual(connectors.compute(spec, Path(folder)), {2022: 62.6})


class ExtraSeriesTests(unittest.TestCase):
    def test_dated_status_sentences_are_removed(self):
        text = {"a": "The USG SDG 8 subgroup has not yet identified a data source for this indicator. Kept."}
        self.assertEqual(build.current_text(text), {"a": "Kept."})

    def test_projections_and_totals_are_handled(self):
        content = ('"sex.label","classif1.label","time","obs_value"\n'
                   '"Total","Age (Youth, adults): 15+","2025","4.2"\n'
                   '"Female","Age (Youth, adults): 15-24","2099","9"\n').encode()
        with tempfile.TemporaryDirectory() as folder:
            spec = {"kind": "ilostat", "code": "X"}
            path = series.path_for(spec, Path(folder))
            path.parent.mkdir(parents=True)
            path.write_bytes(content)
            self.assertEqual(series.rows(spec, Path(folder)),
                             [{"year": 2025, "value": "4.2", "dimensions": {}}])


class FederalSeriesTests(unittest.TestCase):
    def test_malaria_uses_the_last_week_of_a_finished_year(self):
        reports = [{"year": "2024", "week": "51", "m3": "10"}, {"year": "2024", "week": "52", "m3": "20"},
                   {"year": "2999", "week": "1", "m3": "5"}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "cdc").mkdir()
            (root / "bea").mkdir()
            (root / "cdc" / "nndss_malaria.json").write_text(json.dumps(reports), encoding="utf-8")
            (root / "bea" / "nipa_annual_extract.csv").write_text('B230RC,2024,"1,000"\n', encoding="utf-8")
            rows = federal.rows({"kind": "nndss_malaria", "code": "malaria"}, root)
        self.assertEqual(rows, [{"year": 2024, "value": "0.02", "dimensions": {}}])

    def test_ever_married_share(self):
        row = {column: "0" for column in federal.EVER_MARRIED}
        row |= {federal.EVER_MARRIED[0]: "1", federal.NEVER_MARRIED: "99"}
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "census").mkdir()
            (Path(folder) / "census" / "acs_marriage_15_17.json").write_text(
                json.dumps({"2024": row}), encoding="utf-8")
            rows = federal.rows({"kind": "acs_marriage", "code": "female_15_17"}, Path(folder))
        self.assertEqual(rows[0]["value"], "1.0")


    def test_spm_keeps_the_newest_method_and_stops_after_all_races(self):
        table = [{"A": "ALL RACES"}, {"A": "20243", "E": "13", "J": "13.5"}, {"A": "2024", "E": "99"},
                 {"A": "WHITE"}, {"A": "2023", "E": "5"}]
        rows = federal.spm_rows(table)
        self.assertEqual([(r["year"], r["value"]) for r in rows], [(2024, "13.0"), (2024, "13.5")])

    def test_crime_rates_come_from_weighted_totals(self):
        people = federal.weighted_totals(
            [{"sex": "1", "ager": "1", "w": "600"}, {"sex": "2", "ager": "1", "w": "400"}], "w")
        saved = {"2024": {"victimizations": {"1|1|4|1|1": 30.0}, "people": people}}
        rows = {tuple(r["dimensions"].values()): r["value"] for r in federal.ncvs_rates(saved)}
        self.assertEqual((rows[()], rows[("Male",)], rows[("Female",)]), ("30.0", "50.0", "0.0"))

    def test_youth_survey_layout_and_weights(self):
        program = ('@1 Q2 $1.\n@2 Q90 $1.\n@3 WEIGHT 3.\nQ90="Ever parental physical abuse ACEs"\n')
        totals = federal.yrbs_totals(program, "131.0\n211.0\n2 2.0\n")
        self.assertEqual(totals["physical"]["Total"], [1.0, 2.0])
        self.assertEqual(totals["physical"]["Female"], [1.0, 1.0])


class EarthdataTests(unittest.TestCase):
    def test_token_is_not_sent_outside_nasa(self):
        request = urllib.request.Request("https://data.earthdata.nasa.gov/a", headers={"Authorization": "Bearer t"})
        handler = earthdata.TokenStaysWithNasa()
        away = handler.redirect_request(request, None, 302, "", {}, "https://example.cloudfront.net/b")
        near = handler.redirect_request(request, None, 302, "", {}, "https://urs.earthdata.nasa.gov/b")
        self.assertIsNone(away.get_header("Authorization"))
        self.assertEqual(near.get_header("Authorization"), "Bearer t")

    def test_city_rows_combine_and_skip_missing(self):
        table = ("CTR_MN_ISO,Total_POP,Access_POP\nUSA,100,40\nUSA,300,200\nUSA,-9999,-9999\nCAN,9,9\n")
        with tempfile.TemporaryDirectory() as folder:
            path = earthdata.path_for({"code": "transit"}, Path(folder))
            path.parent.mkdir()
            path.write_text(earthdata.us_rows(table), encoding="utf-8")
            self.assertEqual(earthdata.rows({"code": "transit"}, Path(folder))[0]["value"], "60.0")


class LeadSeriesTests(unittest.TestCase):
    def test_marked_stand_in_leads_only_when_newer(self):
        spec = {"indicator": "x", "role": "alternative", "label": "Stand-in, new", "lead": True}
        old = {"Series": f"{build.ARCHIVE}: a", "Year": 2020}
        new = {"Series": f"{build.ALTERNATIVE}: Stand-in, new", "Year": 2024}
        self.assertEqual(build.leading_series("x", [spec], [old, new]), new["Series"])
        self.assertEqual(build.leading_series("x", [spec], [old | {"Year": 2025}, new]), "")


class SurveyTests(unittest.TestCase):
    def test_food_security_counts_households_once(self):
        person = {"HRFS12M1": "3", "PERRP": "41", "HHSUPWGT": "10", "PWSUPWGT": "5", "PESEX": "1", "PRTAGE": "40"}
        child = person | {"PERRP": "43", "PRTAGE": "7", "PWSUPWGT": "15"}
        other = person | {"HRFS12M1": "1", "PWSUPWGT": "80", "HHSUPWGT": "90"}
        totals = surveys.food_totals([person, child, other])
        self.assertEqual(totals["households"], {"3": 10.0, "1": 90.0})
        self.assertEqual(surveys.share(totals["people"], {"3"}), 20.0)
        self.assertEqual(surveys.share(totals["people"], {"3"}, age="Under 18"), 100.0)

    def test_requests_say_who_and_why_without_personal_details(self):
        self.assertIn(identity.HOME, identity.USER_AGENT)
        self.assertIn(identity.REASON, identity.USER_AGENT)
        with mock.patch.dict(os.environ, {"SDG_CONTACT": ""}):
            self.assertNotIn("contact:", identity.user_agent())

if __name__ == "__main__":
    unittest.main()
