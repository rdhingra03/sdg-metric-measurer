"""Connectors for published tables: Census, NAEP, BEA and OECD.

``fetch_*`` functions only download and save. ``read`` only reads saved files
and returns one {year: value} series for each input a connector needs.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import urllib.error
import urllib.parse
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

from .snapshot import download, save_snapshot

POVERTY_URL = (
    "https://www2.census.gov/programs-surveys/cps/tables/time-series/"
    "historical-poverty-people/hstpov{}.xlsx"
)
NAEP_URL = "https://www.nationsreportcard.gov/Dataservice/GetAdhocData.aspx"
NAEP_SCALES = {"reading": "RRPCM", "mathematics": "MRPCM"}
# National main-assessment years already released. Later ones are found by asking.
NAEP_YEARS = "2000,2002,2003,2005,2007,2009,2011,2013,2015,2017,2019,2022,2024"
BEA_API_URL = "https://apps.bea.gov/api/data"
MSTI_URL = (
    "https://sdmx.oecd.org/public/rest/data/OECD.STI.STP,DSD_MSTI@DF_MSTI,/"
    "USA.A.G+T_RS......?startPeriod=2000&format=csvfile"
)
ACS_URL = (
    "https://api.census.gov/data/{}/acs/acs1"
    "?get=B24020_005E,B24020_156E&for=us:1"
)
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

SOURCE_PAGES = {
    "census_poverty": "https://www.census.gov/data/tables/time-series/demo/"
    "income-poverty/historical-poverty-people.html",
    "naep": "https://www.nationsreportcard.gov/",
    "bea_ita": "https://apps.bea.gov/iTable/?reqid=62",
    "bea_industry": "https://apps.bea.gov/iTable/?reqid=150",
    "msti": "https://data-explorer.oecd.org/",
    "acs": "https://data.census.gov/table/ACSDT1Y.B24020",
}


def _key(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is not set")
    return value


def fetch_census_poverty(table: str, root: Path) -> None:
    url = POVERTY_URL.format(table)
    content = download(url)
    if not content.startswith(b"PK"):
        raise ValueError("Census did not return a spreadsheet")
    save_snapshot(root / "census", f"hstpov{table}.xlsx", content, url)


def _naep_years(subject: str, grade: str) -> str:
    """NAEP rejects a request naming a year the grade was never assessed."""

    skip = {"2000"} if (subject, grade) == ("reading", "8") else set()
    return ",".join(y for y in NAEP_YEARS.split(",") if y not in skip)


def _naep_request(subject: str, grade: str, variable: str, years: str) -> tuple[list, str]:
    query = {
        "type": "data", "subject": subject, "grade": grade,
        "subscale": NAEP_SCALES[subject], "variable": variable,
        "jurisdiction": "NT", "stattype": "ALC:BB", "Year": years,
    }
    url = f"{NAEP_URL}?{urllib.parse.urlencode(query)}"
    result = json.loads(download(url)).get("result")
    if not isinstance(result, list) or not result:
        raise ValueError("NAEP returned no results")
    return [
        {"variable": variable, "year": r["year"], "group": r["varValue"], "below_basic": r["value"]}
        for r in result
    ], url


def _later_naep_rows(subject: str, grade: str, variable: str) -> list:
    """Ask for each year after the listed ones, one at a time.

    NAEP answers "bad request" for a year it has no results for.
    """

    rows = []
    last = max(int(y) for y in NAEP_YEARS.split(","))
    for year in range(last + 1, date.today().year + 1):
        try:
            found, _ = _naep_request(subject, grade, variable, str(year))
        except urllib.error.HTTPError as error:
            if error.code == 400:
                continue
            raise
        rows += [r for r in found if r["year"] == year and 0 <= r["below_basic"] <= 100]
    return rows


def fetch_naep(subject: str, grade: str, root: Path) -> None:
    rows, url = [], ""
    for variable in ("TOTAL", "GENDER"):
        found, url = _naep_request(subject, grade, variable, _naep_years(subject, grade))
        rows += found + _later_naep_rows(subject, grade, variable)
    content = json.dumps(rows, indent=0, sort_keys=True).encode()
    save_snapshot(root / "naep", f"{subject}_{grade}.json", content, url)


def _bea_data(parameters: dict) -> list:
    """Return the data rows of one BEA request, without the echoed key."""

    public = {"method": "GetData", "ResultFormat": "JSON", **parameters}
    url = f"{BEA_API_URL}?{urllib.parse.urlencode(public)}"
    reply = json.loads(download(f"{url}&UserID={_key('BEA_API_KEY')}"))["BEAAPI"]
    results = reply.get("Results") or {}
    if isinstance(results, list):
        results = results[0]
    rows = results.get("Data")
    if not rows:
        raise ValueError(f"BEA returned no rows for {parameters}")
    return rows if isinstance(rows, list) else [rows]


def fetch_bea_ita(codes: list[str], root: Path) -> None:
    saved = {}
    for code in codes:
        saved[code] = _bea_data(
            {"DataSetName": "ITA", "Indicator": code, "AreaOrCountry": "AllCountries",
             "Frequency": "A", "Year": "ALL"}
        )
    content = json.dumps(saved, indent=0, sort_keys=True).encode()
    save_snapshot(root / "bea", "ita_annual.json", content, f"{BEA_API_URL}?DataSetName=ITA")


def fetch_bea_industry(codes: list[str], root: Path) -> None:
    """Value added as a percentage of GDP (GDP by industry, table 5)."""

    rows = _bea_data(
        {"DataSetName": "GDPbyIndustry", "TableID": "5", "Industry": ",".join(codes),
         "Frequency": "A", "Year": "ALL"}
    )
    content = json.dumps(rows, indent=0, sort_keys=True).encode()
    save_snapshot(
        root / "bea", "value_added_share.json", content, f"{BEA_API_URL}?DataSetName=GDPbyIndustry"
    )


def fetch_msti(root: Path) -> None:
    content = download(MSTI_URL)
    if b"OBS_VALUE" not in content[:2000]:
        raise ValueError("OECD did not return a data table")
    save_snapshot(root / "oecd", "msti_usa.csv", content, MSTI_URL)


def fetch_acs(root: Path, first_year: int = 2010) -> None:
    """Management occupations by sex, full-time year-round workers (B24020)."""

    saved, key = {}, _key("CENSUS_API_KEY")
    for year in range(first_year, date.today().year):
        try:
            reply = json.loads(download(f"{ACS_URL.format(year)}&key={key}"))
        except urllib.error.HTTPError as error:
            # 1-year estimates were not released for 2020; the latest may not exist.
            if error.code == 404:
                continue
            raise
        saved[str(year)] = {"male": reply[1][0], "female": reply[1][1]}
    if not saved:
        raise ValueError("the ACS returned no years")
    content = json.dumps(saved, indent=0, sort_keys=True).encode()
    save_snapshot(root / "census", "acs_managers.json", content, ACS_URL.format("YEAR"))


def sheet_rows(content: bytes, number: int = 1) -> list[dict[str, str]]:
    """Return one worksheet of an .xlsx file as {column letter: text} rows."""

    with zipfile.ZipFile(io.BytesIO(content)) as book:
        shared = ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
        strings = [
            "".join(t.text or "" for t in item.iter(f"{SHEET}t"))
            for item in shared.iter(f"{SHEET}si")
        ]
        sheet = ElementTree.fromstring(book.read(f"xl/worksheets/sheet{number}.xml"))
    rows = []
    for row in sheet.iter(f"{SHEET}row"):
        cells = {}
        for cell in row.iter(f"{SHEET}c"):
            value = cell.find(f"{SHEET}v")
            if value is not None:
                text = strings[int(value.text)] if cell.get("t") == "s" else value.text
                cells[re.sub(r"\d", "", cell.get("r"))] = text
        rows.append(cells)
    return rows


def first_block(rows: list[dict[str, str]], column: str) -> dict[int, float]:
    """Read one column of the first block of years (the all-races figures).

    A year listed twice has a revised figure first, which is the one kept.
    """

    values: dict[int, float] = {}
    started = False
    for cells in rows:
        label = re.match(r"\s*((?:19|20)\d\d)\b", cells.get("A", ""))
        if not label:
            if started:
                break
            continue
        started = True
        year = int(label[1])
        if year not in values and re.fullmatch(r"\d+(\.\d+)?", cells.get(column, "")):
            values[year] = round(float(cells[column]), 1)
    return values


def _number(text) -> float:
    return float(str(text).replace(",", ""))


def read(spec: dict, root: Path) -> list[dict[int, float]] | None:
    """Return the saved series for ``spec``, or None if it is another kind."""

    kind, codes = spec["kind"], spec.get("codes", [])
    if kind == "census_poverty":
        table, column = codes
        content = (root / "census" / f"hstpov{table}.xlsx").read_bytes()
        return [first_block(sheet_rows(content), column)]
    if kind == "naep":
        subject, grade, variable, group = codes
        saved = json.loads((root / "naep" / f"{subject}_{grade}.json").read_bytes())
        # Suppressed or unassessed years carry codes such as -899.
        return [{
            int(r["year"]): 100 - r["below_basic"]
            for r in saved
            if r["variable"] == variable and r["group"] == group and 0 <= r["below_basic"] <= 100
        }]
    if kind == "bea_ita":
        saved = json.loads((root / "bea" / "ita_annual.json").read_bytes())
        return [
            {int(r["TimePeriod"]): _number(r["DataValue"]) for r in saved[code] if r["DataValue"]}
            for code in codes
        ]
    if kind == "bea_industry":
        saved = json.loads((root / "bea" / "value_added_share.json").read_bytes())
        return [
            {int(r["Year"]): _number(r["DataValue"]) for r in saved if r["Industry"] == code}
            for code in codes
        ]
    if kind == "msti":
        text = (root / "oecd" / "msti_usa.csv").read_text(encoding="utf-8-sig")
        records = list(csv.DictReader(io.StringIO(text)))
        series = []
        for code in codes:
            measure, unit = code.split(":")
            series.append({
                int(r["TIME_PERIOD"]): float(r["OBS_VALUE"])
                for r in records
                if r["MEASURE"] == measure and r["UNIT_MEASURE"] == unit
                and r["TRANSFORMATION"] == "_Z" and r["OBS_VALUE"]
            })
        return series
    if kind == "acs":
        saved = json.loads((root / "census" / "acs_managers.json").read_bytes())
        female = {int(y): float(r["female"]) for y, r in saved.items()}
        everyone = {int(y): float(r["female"]) + float(r["male"]) for y, r in saved.items()}
        return [female, everyone]
    return None
