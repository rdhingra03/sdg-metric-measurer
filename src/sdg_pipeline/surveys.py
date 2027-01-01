"""Series computed from raw federal survey records and counts served by APIs.

``fetch`` downloads survey records and keeps only weighted totals (the records
run to millions); ``rows`` turns the saved totals into rates.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
from datetime import date
from pathlib import Path

from .snapshot import download, save_snapshot

CENSUS_URL = "https://api.census.gov/data/{}"
SOD_URL = "https://banks.data.fdic.gov/api/sod"

PAGES = {
    "foodsec": "https://www.census.gov/data/datasets/time-series/demo/cps/cps-supp_cps-repwgt/cps-food-security.html",
    "unbanked": "https://www.fdic.gov/household-survey",
    "spm_micro": "https://www.census.gov/data/developers/data-sets/census-microdata-api/cps/asec.html",
    "broadband": "https://data.census.gov/table/ACSDT1Y.B28005",
    "bank_offices": "https://banks.data.fdic.gov/",
}
FILES = {
    "foodsec": "census/food_security_totals.json",
    "unbanked": "census/unbanked_totals.json",
    "spm_micro": "census/spm_totals.json",
    "broadband": "census/acs_broadband.json",
    "bank_offices": "fdic/offices_and_adults.json",
}
# Household reference person: codes 1 and 2 through 2019, 40 and 41 since.
REFERENCE_PERSON = {"1", "2", "40", "41"}
SEX = {"1": "Male", "2": "Female"}


def path_for(spec: dict, root: Path) -> Path:
    return root / FILES[spec["kind"]]


def age_group(age: str) -> str:
    years = int(age)
    return "Under 18" if years < 18 else "18 to 64" if years < 65 else "65 and over"


def _census(path: str, columns: list[str], where: str = "") -> list[dict] | None:
    """Rows from a Census API dataset, or None where it does not exist."""

    key = os.environ.get("CENSUS_API_KEY", "").strip()
    if not key:
        raise ValueError("CENSUS_API_KEY is not set")
    url = f"{CENSUS_URL.format(path)}?get={','.join(columns)}{where}"
    try:
        reply = json.loads(download(f"{url}&key={key}"))
    except urllib.error.HTTPError as error:
        if error.code in (400, 404):  # year not released, or variables absent
            return None
        raise
    return [dict(zip(reply[0], row)) for row in reply[1:]]


def add(totals: dict, key: str, weight: str) -> None:
    totals[key] = round(totals.get(key, 0) + float(weight), 2)


def food_totals(records: list[dict]) -> dict:
    households, people = {}, {}
    for r in records:
        status = r["HRFS12M1"]
        if status not in ("1", "2", "3"):
            continue
        if r["PERRP"] in REFERENCE_PERSON:
            add(households, status, r["HHSUPWGT"])
        if float(r["PWSUPWGT"]) > 0 and r["PESEX"] in SEX and int(r["PRTAGE"]) >= 0:
            add(people, f"{status}|{r['PESEX']}|{age_group(r['PRTAGE'])}", r["PWSUPWGT"])
    return {"households": households, "people": people}


def _poverty_totals(records: list[dict]) -> dict:
    people: dict[str, float] = {}
    for r in records:
        if r["SPM_POOR"] in ("0", "1"):
            add(people, f"{r['SPM_POOR']}|{r['A_SEX']}|{age_group(r['A_AGE'])}", r["MARSUPWT"])
    return people


def fetch(spec: dict, root: Path) -> None:
    kind, saved, this_year = spec["kind"], {}, date.today().year
    if kind == "foodsec":
        columns = ["HRFS12M1", "PERRP", "HHSUPWGT", "PWSUPWGT", "PESEX", "PRTAGE"]
        for year in range(2001, this_year + 1):
            if records := _census(f"{year}/cps/foodsec/dec", columns):
                saved[str(year)] = food_totals(records)
        url = CENSUS_URL.format("YEAR/cps/foodsec/dec")
    elif kind == "unbanked":
        for year in range(2009, this_year + 1):
            # The account question was HES2 until 2019, then HEB20.
            for question in ("HEB20", "HES2"):
                records = _census(f"{year}/cps/unbank/jun", [question, "HHSUPWGT", "PERRP"])
                if records:
                    totals: dict[str, float] = {}
                    for r in records:
                        if r["PERRP"] in REFERENCE_PERSON and r[question] in ("1", "2"):
                            add(totals, r[question], r["HHSUPWGT"])
                    saved[str(year)] = totals
                    break
        url = CENSUS_URL.format("YEAR/cps/unbank/jun")
    elif kind == "spm_micro":
        # Each March survey reports poverty for the year before.
        for year in range(2015, this_year + 1):
            columns = ["SPM_POOR", "MARSUPWT", "A_SEX", "A_AGE"]
            if records := _census(f"{year}/cps/asec/mar", columns):
                saved[str(year - 1)] = _poverty_totals(records)
        url = CENSUS_URL.format("YEAR/cps/asec/mar")
    elif kind == "broadband":
        for year in range(2017, this_year):
            labels = _labels(year)
            if labels is None:
                continue
            records = _census(f"{year}/acs/acs1", list(labels), "&for=us:1")
            if records:
                saved[str(year)] = {labels[k]: float(records[0][k]) for k in labels}
        url = CENSUS_URL.format("YEAR/acs/acs1")
    elif kind == "bank_offices":
        columns = [f"B01001_{n:03d}E" for n in [*range(6, 26), *range(30, 50)]]  # aged 15 and over
        for year in range(2010, this_year):
            records = _census(f"{year}/acs/acs1", columns, "&for=us:1")
            if not records:
                continue
            query = urllib.parse.urlencode({"filters": f"YEAR:{year}", "fields": "YEAR", "limit": 1})
            offices = json.loads(download(f"{SOD_URL}?{query}"))["meta"]["total"]
            if offices:
                adults = sum(float(records[0][c]) for c in columns)
                saved[str(year)] = {"offices": offices, "adults": adults}
        url = SOD_URL
    else:
        raise ValueError(f"unknown source kind {kind}")
    if not saved:
        raise ValueError(f"{kind} returned no years")
    path = path_for(spec, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(saved, indent=0, sort_keys=True).encode()
    save_snapshot(path.parent, path.name, content, url)


def _labels(year: int) -> dict | None:
    """The B28005 variables needed, keyed by code, valued "age|measure"."""

    try:
        reply = json.loads(download(f"{CENSUS_URL.format(f'{year}/acs/acs1')}/groups/B28005.json"))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise
    wanted = {}
    for code, item in reply["variables"].items():
        if not re.fullmatch(r"B28005_\d{3}E", code):
            continue
        parts = [p.strip(" :") for p in item["label"].split("!!")]
        age = next((p for p in parts if "years" in p), None)
        if age and parts[-1] == age:
            wanted[code] = f"{age}|people"
        elif age and parts[-1].lower() == "with a broadband internet subscription":
            wanted[code] = f"{age}|broadband"
    return wanted


def _record(year, value, dimensions=None) -> dict:
    return {"year": int(year), "value": str(value), "dimensions": dimensions or {}}


def share(totals: dict, wanted: set, **match: str) -> float | None:
    """Percent of weight whose status is wanted; keys are "status|sex|age"."""

    top = bottom = 0.0
    for key, weight in totals.items():
        status, *rest = key.split("|")
        values = dict(zip(("sex", "age"), rest))
        if any(values.get(name) != value for name, value in match.items()):
            continue
        bottom += weight
        top += weight if status in wanted else 0
    return round(100 * top / bottom, 1) if bottom else None


def _breakdown(year: str, totals: dict, wanted: set) -> list[dict]:
    groups = [({}, {})]
    groups += [({"Sex": name}, {"sex": code}) for code, name in SEX.items()]
    groups += [({"Age": a}, {"age": a}) for a in ("Under 18", "18 to 64", "65 and over")]
    return [
        _record(year, value, dimensions)
        for dimensions, match in groups
        if (value := share(totals, wanted, **match)) is not None
    ]


def rows(spec: dict, root: Path) -> list[dict]:
    kind, code = spec["kind"], spec["code"]
    saved = json.loads(path_for(spec, root).read_bytes())
    records = []
    for year, totals in sorted(saved.items()):
        if kind == "foodsec":
            # Code: very_low or insecure, for people or households.
            level, unit = code.split(":")
            wanted = {"3"} if level == "very_low" else {"2", "3"}
            if unit == "people":
                records += _breakdown(year, totals["people"], wanted)
            else:
                records.append(_record(year, share(totals["households"], wanted)))
        elif kind == "unbanked":
            records.append(_record(year, share(totals, {"1"})))
        elif kind == "spm_micro":
            records += _breakdown(year, totals, {"1"})
        elif kind == "broadband":
            ages = sorted({k.split("|")[0] for k in totals})
            people = sum(totals[f"{a}|people"] for a in ages)
            have = sum(totals[f"{a}|broadband"] for a in ages)
            records.append(_record(year, round(100 * have / people, 1)))
            records += [
                _record(year, round(100 * totals[f"{a}|broadband"] / totals[f"{a}|people"], 1),
                        {"Age": a})
                for a in ages
            ]
        elif kind == "bank_offices":
            records.append(_record(year, round(100000 * totals["offices"] / totals["adults"], 1)))
    return records
