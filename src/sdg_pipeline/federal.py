"""Series for indicators the former site left empty.

Most come from U.S. federal services; material footprint and aid come from the OECD.
``fetch`` only downloads and saves. ``rows`` only reads the saved files.
"""

from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import urllib.error
import urllib.parse
from datetime import date
from pathlib import Path

from . import browser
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
# The number in this path is the Census report's, which rises every year.
SPM_URL = "https://www2.census.gov/programs-surveys/demo/tables/p60/{}/table_8_spm_hist.xlsx"
SPM_REPORTS = range(310, 289, -1)
SPM_COLUMNS = {"E": {}, "J": {"Age": "Under 18"}, "O": {"Age": "18 to 64"}, "T": {"Age": "65 and over"}}
NASS_URL = "https://quickstats.nass.usda.gov/api/api_GET/"
PRODUCERS = "PRODUCERS, (ALL), {} - NUMBER OF PRODUCERS"
NCVS_URL = "https://api.ojp.gov/bjsdataset/v1/{}.csv"
NCVS_VICTIMS, NCVS_PEOPLE = "gcuy-rt5g", "r4j4-fdwx"
NCVS_OFFENSES = {"1", "3", "4"}  # rape or sexual assault, aggravated and simple assault
NCVS_SEX = {"1": "Male", "2": "Female"}
NCVS_AGE = {"1": "12 to 17", "2": "18 to 24", "3": "25 to 34",
            "4": "35 to 49", "5": "50 to 64", "6": "65 and over"}
BRFSS_URL = "https://data.cdc.gov/resource/hn4x-zwk7.json"
BRFSS_QUESTIONS = {"fruit": "%fruit less than one time daily%",
                   "vegetables": "%vegetables less than one time daily%"}
# Youth Risk Behavior Survey, 2023: adverse childhood experiences (one-time report).
ACES_URL = "https://www.cdc.gov/mmwr/volumes/73/su/su7304a5.htm"
ACES_YEAR = 2023
ACES_COLUMNS = {"emotional": 2, "physical": 3, "sexual": 4}

PAGES = {
    "ers_farm": "https://www.ers.usda.gov/data-products/arms-farm-financial-and-crop-production-practices",
    "yrbs": "https://data.cdc.gov/d/svam-8dhg",
    "nndss_malaria": "https://data.cdc.gov/d/x9gk-5huc",
    "acs_marriage": "https://data.census.gov/table/ACSDT1Y.B12002",
    "nipa_per_capita": "https://apps.bea.gov/iTable/?reqid=19",
    "oecd_material": "https://data-explorer.oecd.org/",
    "bea_tourism": TOURISM_PAGE,
    "oecd_aid": "https://data-explorer.oecd.org/",
    "census_spm": "https://www.census.gov/topics/income-poverty/supplemental-poverty-measure.html",
    "nass_producers": "https://quickstats.nass.usda.gov/",
    "ncvs": "https://bjs.ojp.gov/national-crime-victimization-survey-ncvs-api",
    "brfss_diet": "https://data.cdc.gov/d/hn4x-zwk7",
    "yrbs_aces": ACES_URL,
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
        "census_spm": "census/spm_by_age.xlsx",
        "nass_producers": "usda/producers_by_sex.json",
        "ncvs": "bjs/ncvs_totals.json",
        "brfss_diet": f"cdc/brfss_{spec.get('code')}.json",
        "yrbs_aces": "cdc/yrbs_aces.json",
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
    elif kind == "census_spm":
        for number in SPM_REPORTS:  # newest report first
            url = SPM_URL.format(number)
            try:
                content = download(url)
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    continue
                raise
            if content[:2] == b"PK":
                _save(spec, root, content, url)
                return
        raise ValueError("no Census poverty table found")
    elif kind == "nass_producers":
        query = {"source_desc": "CENSUS", "agg_level_desc": "NATIONAL",
                 "commodity_desc": "PRODUCERS", "domain_desc": "TOTAL"}
        url = f"{NASS_URL}?{urllib.parse.urlencode(query)}"
        reply = json.loads(download(f"{url}&key={_key('NASS_API_KEY')}"))
        wanted = {PRODUCERS.format(sex) for sex in ("FEMALE", "MALE")}
        saved = [
            {"item": r["short_desc"], "year": r["year"], "value": r["Value"]}
            for r in reply.get("data") or []
            if r["short_desc"] in wanted
        ]
        if not saved:
            raise ValueError("NASS returned no producer counts")
        _save(spec, root, saved, url)
    elif kind == "ncvs":
        # The survey's rows run to millions, so only weighted totals are kept.
        saved = {}
        for year in range(2000, date.today().year):
            victims = _ncvs_rows(NCVS_VICTIMS, year, "sex,ager,newoff,newwgt")
            if not victims:
                continue
            people = _ncvs_rows(NCVS_PEOPLE, year, "sex,ager,wgtpercy")
            saved[str(year)] = {
                "victimizations": weighted_totals(
                    (r for r in victims if r["newoff"] in NCVS_OFFENSES), "newwgt"),
                "people": weighted_totals(people, "wgtpercy"),
            }
        if not saved:
            raise ValueError("BJS returned no survey years")
        _save(spec, root, saved, NCVS_URL.format(NCVS_VICTIMS))
    elif kind == "brfss_diet":
        where = (f"locationabbr='US' AND stratification1='Female' AND "
                 f"question like '{BRFSS_QUESTIONS[spec['code']]}'")
        url = f"{BRFSS_URL}?{urllib.parse.urlencode({'$where': where, '$limit': 500})}"
        saved = json.loads(download(url))
        if not saved:
            raise ValueError("CDC returned no diet rows")
        _save(spec, root, saved, url)
    elif kind == "yrbs_aces":
        saved = aces_table(browser.get_page(ACES_URL))
        _save(spec, root, saved, ACES_URL)
    elif kind != "nipa_per_capita":  # that one is fetched with the other BEA series
        raise ValueError(f"unknown source kind {kind}")


def _ncvs_rows(dataset: str, year: int, columns: str) -> list[dict]:
    # BJS refuses $where filters here; a plain year filter is accepted.
    url = f"{NCVS_URL.format(dataset)}?year={year}&$select={columns}&$limit=2000000"
    return list(csv.DictReader(io.StringIO(download(url).decode("utf-8-sig"))))


def weighted_totals(rows, weight: str) -> dict:
    """Sum the weights by sex and age code, keyed as "sex|age"."""

    totals: dict[str, float] = {}
    for r in rows:
        key = f"{r['sex']}|{r['ager']}"
        totals[key] = round(totals.get(key, 0) + float(r[weight]), 3)
    return totals


def aces_table(page: str) -> dict:
    """Read the female, male and total percentages from the CDC report."""

    for table in re.findall(r"<table.*?</table>", page, re.S):
        rows = [
            [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", cell)).split())
             for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", line, re.S)]
            for line in re.findall(r"<tr.*?</tr>", table, re.S)
        ]
        found = {r[0]: r for r in rows if r and r[0] in ("Female", "Male", "Total") and len(r) > 4}
        if len(found) == 3 and "Physical abuse" in " ".join(" ".join(r) for r in rows[:3]):
            return {
                group: {name: float(r[column].split()[0]) for name, column in ACES_COLUMNS.items()}
                for group, r in found.items()
            }
    raise ValueError("the abuse table was not found in the CDC report")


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


def spm_rows(table: list[dict]) -> list[dict]:
    """Poverty rates for all races; the first row of a year is the newest method."""

    records, seen, inside = [], set(), False
    for cells in table:
        label = cells.get("A", "").strip()
        if label == "ALL RACES":
            inside = True
        elif inside and not re.match(r"(19|20)\d\d", label):
            break
        elif inside and label[:4] not in seen:
            seen.add(label[:4])
            records += [
                _record(label[:4], round(float(cells[column]), 1), dict(dimensions))
                for column, dimensions in SPM_COLUMNS.items()
                if cells.get(column)
            ]
    return records


def ncvs_rates(saved: dict) -> list[dict]:
    """Victimizations per 1,000 people aged 12 or older: all, by sex and by age."""

    records = []
    for year, totals in sorted(saved.items()):
        groups = [({}, lambda sex, age: True)]
        groups += [({"Sex": name}, lambda sex, age, c=code: sex == c) for code, name in NCVS_SEX.items()]
        groups += [({"Age": name}, lambda sex, age, c=code: age == c) for code, name in NCVS_AGE.items()]
        for dimensions, matches in groups:
            count, people = (
                sum(v for k, v in totals[part].items() if matches(*k.split("|")))
                for part in ("victimizations", "people")
            )
            if people:
                records.append(_record(year, round(1000 * count / people, 1), dimensions))
    return records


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
    if kind == "census_spm":
        return spm_rows(sheet_rows(path.read_bytes()))
    saved = json.loads(path.read_bytes())
    if kind == "nass_producers":
        counts: dict[str, dict[str, float]] = {}
        for r in saved:
            sex = "Female" if "FEMALE" in r["item"] else "Male"
            counts.setdefault(r["year"], {})[sex] = float(r["value"].replace(",", ""))
        return [
            _record(y, round(100 * c["Female"] / (c["Female"] + c["Male"]), 1))
            for y, c in sorted(counts.items(), key=lambda item: int(item[0]))
            if len(c) == 2
        ]
    if kind == "ncvs":
        return ncvs_rates(saved)
    if kind == "brfss_diet":
        return [
            _record(r["yearstart"], r["data_value"], {"Sex": "Female"})
            for r in sorted(saved, key=lambda r: r["yearstart"])
            if r.get("data_value")
        ]
    if kind == "yrbs_aces":
        return [
            _record(ACES_YEAR, values[code], {} if group == "Total" else {"Sex": group})
            for group, values in saved.items()
        ]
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
