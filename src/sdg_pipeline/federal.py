"""Series for indicators the former site left empty.

Most come from U.S. federal services; material footprint comes from the OECD.
``fetch`` only downloads and saves. ``rows`` only reads the saved files.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import urllib.error
import urllib.parse
from datetime import date
from pathlib import Path

from .snapshot import download, save_snapshot
from .tables import sheet_rows

ERS_URL = "https://api.ers.usda.gov/data/arms/surveydata"
YRBS_URL = "https://data.cdc.gov/resource/svam-8dhg.json"
NNDSS_URL = "https://data.cdc.gov/resource/x9gk-5huc.json"
ACS_URL = "https://api.census.gov/data/{}/acs/acs1"
OECD_URL = (
    "https://sdmx.oecd.org/public/rest/data/OECD.ENV.EPI,"
    "DSD_MATERIAL_RESOURCES@DF_MATERIAL_RESOURCES,/USA.......?startPeriod=2000&format=csvfile"
)
DAC5_URL = (
    "https://sdmx.oecd.org/public/rest/data/OECD.DCD.FSD,DSD_DAC1@DF_DAC5,/USA......"
    "?startPeriod=2000&format=csvfile"
)
TOURISM_PAGE = "https://www.bea.gov/tourism-satellite-accounts-data-sheets"
# Females aged 15-17 in ACS table B12002: never married, then every other status.
NEVER_MARRIED = "B12002_097E"
EVER_MARRIED = ["B12002_113E", "B12002_129E", "B12002_144E", "B12002_159E", "B12002_174E"]
SMALL_FARM = "Less than $100,000"

PAGES = {
    "ers_farm": "https://www.ers.usda.gov/data-products/arms-farm-financial-and-crop-production-practices",
    "yrbs": "https://data.cdc.gov/d/svam-8dhg",
    "nndss_malaria": "https://data.cdc.gov/d/x9gk-5huc",
    "acs_marriage": "https://data.census.gov/table/ACSDT1Y.B12002",
    "nipa_per_capita": "https://apps.bea.gov/iTable/?reqid=19",
    "oecd_material": "https://data-explorer.oecd.org/",
    "bea_tourism": TOURISM_PAGE,
    "oecd_aid": "https://data-explorer.oecd.org/",
}


def _key(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is not set")
    return value


def path_for(spec: dict, root: Path) -> Path | None:
    name = {
        "ers_farm": "usda/arms_farms.json",
        "yrbs": "cdc/yrbs_forced_sex.json",
        "nndss_malaria": "cdc/nndss_malaria.json",
        "acs_marriage": "census/acs_marriage_15_17.json",
        "oecd_material": "oecd/material_resources_usa.csv",
        "bea_tourism": "bea/tourism_employment.json",
        "oecd_aid": "oecd/dac5_usa.csv",
        "nipa_per_capita": "bea/nipa_annual_extract.csv",
    }.get(spec["kind"])
    return root / name if name else None


def _save(spec: dict, root: Path, data, url: str) -> None:
    path = path_for(spec, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = data if isinstance(data, bytes) else json.dumps(data, indent=0, sort_keys=True).encode()
    save_snapshot(path.parent, path.name, content, url)


def fetch(spec: dict, root: Path) -> None:
    kind = spec["kind"]
    if kind == "ers_farm":
        saved, key = [], _key("GSA_API_KEY")
        years = ",".join(str(y) for y in range(2000, date.today().year))
        for variable in ("vprodtot", "infi", "kount"):
            query = {"year": years, "variable": variable, "category": "sal", "state": "all"}
            url = f"{ERS_URL}?{urllib.parse.urlencode(query)}"
            reply = json.loads(download(f"{url}&api_key={key}"))
            saved += [
                {"variable": variable, "year": r["stat_Year"], "estimate": r["estimate"]}
                for r in reply.get("data") or []
                if r["categoryValue"] == SMALL_FARM and r["farmType"] == "All Farms"
            ]
        if not saved:
            raise ValueError("ERS returned no small-farm rows")
        _save(spec, root, saved, ERS_URL)
    elif kind == "yrbs":
        where = (
            "locationabbr='XX' AND greater_risk_question="
            "'Were ever physically forced to have sexual intercourse' AND race='Total' "
            "AND grade='Total'"
        )
        url = f"{YRBS_URL}?{urllib.parse.urlencode({'$where': where, '$limit': 500})}"
        saved = json.loads(download(url))
        if not saved:
            raise ValueError("CDC returned no survey rows")
        _save(spec, root, saved, url)
    elif kind == "nndss_malaria":
        where = "label='Malaria' AND states='US RESIDENTS'"
        url = f"{NNDSS_URL}?{urllib.parse.urlencode({'$where': where, '$limit': 5000})}"
        saved = json.loads(download(url))
        if not saved:
            raise ValueError("CDC returned no malaria rows")
        _save(spec, root, saved, url)
    elif kind == "acs_marriage":
        saved, key = {}, _key("CENSUS_API_KEY")
        columns = [NEVER_MARRIED, *EVER_MARRIED]
        for year in range(2010, date.today().year):
            url = f"{ACS_URL.format(year)}?get={','.join(columns)}&for=us:1"
            try:
                reply = json.loads(download(f"{url}&key={key}"))
            except urllib.error.HTTPError as error:
                if error.code == 404:  # not released, as for 2020
                    continue
                raise
            saved[str(year)] = dict(zip(reply[0], reply[1]))
        if not saved:
            raise ValueError("the ACS returned no years")
        _save(spec, root, saved, ACS_URL.format("YEAR"))
    elif kind == "oecd_material":
        content = download(OECD_URL)
        if b"OBS_VALUE" not in content[:2000]:
            raise ValueError("OECD did not return a data table")
        _save(spec, root, content, OECD_URL)
    elif kind == "oecd_aid":
        content = download(DAC5_URL)
        if b"OBS_VALUE" not in content[:2000]:
            raise ValueError("OECD did not return a data table")
        _save(spec, root, content, DAC5_URL)
    elif kind == "bea_tourism":
        page = download(TOURISM_PAGE).decode("utf-8", "replace")
        saved = {}
        for link, year in re.findall(r'href="([^"]+/Tour(\d{4})AU\d\d\.xlsx)"', page):
            if year in saved:  # the first link listed is the newest revision
                continue
            value = direct_tourism_employment(download(urllib.parse.urljoin(TOURISM_PAGE, link)))
            if value:
                saved[year] = value
        if not saved:
            raise ValueError("no tourism employment found in BEA's workbooks")
        _save(spec, root, saved, TOURISM_PAGE)
    elif kind != "nipa_per_capita":  # that one is fetched with the other BEA series
        raise ValueError(f"unknown source kind {kind}")


def direct_tourism_employment(content: bytes) -> float | None:
    """Total tourism employment, thousands, from the employment-by-industry table."""

    for sheet in range(1, 13):
        try:
            rows = sheet_rows(content, sheet)
        except KeyError:
            return None
        title = " ".join(rows[0].values()) if rows else ""
        if "Employment and Compensation" not in title:
            continue
        for cells in rows:
            if cells.get("A", "").strip() == "Total" and cells.get("E"):
                return float(cells["E"])
    return None


def _record(year, value, dimensions=None) -> dict:
    return {"year": int(year), "value": str(value), "dimensions": dimensions or {}}


def _nipa(root: Path, code: str) -> dict[int, float]:
    text = (root / "bea" / "nipa_annual_extract.csv").read_text(encoding="utf-8")
    return {
        int(r[1]): float(r[2].replace(",", ""))
        for r in csv.reader(io.StringIO(text))
        if r and r[0] == code
    }


def rows(spec: dict, root: Path) -> list[dict]:
    kind, code = spec["kind"], spec["code"]
    if kind == "nipa_per_capita":
        # Millions of dollars over thousands of people gives thousands per person.
        spending, people = _nipa(root, code), _nipa(root, "B230RC")
        return [
            _record(y, round(v / people[y] * 1000, 1))
            for y, v in sorted(spending.items())
            if people.get(y)
        ]
    path = path_for(spec, root)
    if kind == "oecd_material":
        measure, unit = code.split(":")
        records = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
        return [
            _record(r["TIME_PERIOD"], float(r["OBS_VALUE"]) * 10 ** int(r.get("UNIT_MULT") or 0))
            for r in records
            if r["MEASURE"] == measure and r["UNIT_MEASURE"] == unit
            and r["GROUP"] == "TOT" and r["OBS_VALUE"]
        ]
    if kind == "oecd_aid":
        # Bilateral ODA commitments (measure 528), current prices; code is the sector.
        records = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
        return [
            _record(r["TIME_PERIOD"], round(float(r["OBS_VALUE"]) * 10 ** int(r["UNIT_MULT"] or 0)))
            for r in records
            if r["SECTOR"] == code and r["MEASURE"] == "528" and r["PRICE_BASE"] == "V"
            and r["OBS_VALUE"]
        ]
    saved = json.loads(path.read_bytes())
    if kind == "ers_farm":
        by_variable = {
            v: {r["year"]: r["estimate"] for r in saved if r["variable"] == v}
            for v in ("vprodtot", "infi", "kount")
        }
        if code == "infi":
            return [_record(y, v) for y, v in sorted(by_variable["infi"].items())]
        farms = by_variable["kount"]
        return [
            _record(y, round(v * 1000 / farms[y]))
            for y, v in sorted(by_variable["vprodtot"].items())
            if farms.get(y)
        ]
    if kind == "yrbs":
        return [
            _record(
                r["year"],
                round(float(r["greater_risk_data_value"]), 1),
                {} if r["sex"] == "Total" else {"Sex": r["sex"]},
            )
            for r in saved
            if r.get("greater_risk_data_value")
        ]
    if kind == "nndss_malaria":
        # The last weekly report of a year carries that year's cumulative count.
        last: dict[int, dict] = {}
        for r in saved:
            year = int(r["year"])
            if year < date.today().year and int(r["week"]) > int(last.get(year, {}).get("week", 0)):
                last[year] = r
        people = _nipa(root, "B230RC")
        return [
            _record(y, round(float(r["m3"]) / people[y], 5))
            for y, r in sorted(last.items())
            if r.get("m3") and people.get(y)
        ]
    if kind == "acs_marriage":
        records = []
        for year, row in sorted(saved.items()):
            married = sum(float(row[c]) for c in EVER_MARRIED)
            records.append(
                _record(year, round(100 * married / (married + float(row[NEVER_MARRIED])), 2))
            )
        return records
    if kind == "bea_tourism":
        return [_record(y, v) for y, v in sorted(saved.items())]
    raise ValueError(f"unknown source kind {kind}")
