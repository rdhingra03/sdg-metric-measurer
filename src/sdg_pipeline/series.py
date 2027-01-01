"""Extra series from public services, listed in metadata/series_sources.json.

Unlike a connector, one entry here can yield many rows: every year and every
breakdown the service publishes. ``fetch`` only downloads and saves; ``rows``
only reads the saved file.
"""

from __future__ import annotations

import csv
import io
import json
import urllib.parse
from datetime import date
from pathlib import Path

from . import earthdata, federal, surveys
from .snapshot import download, save_snapshot

ILO_URL = "https://rplumber.ilo.org/data/indicator/?id={}&ref_area=USA&format=.csv&type=label"
WHO_URL = "https://ghoapi.azureedge.net/api/{}?" + urllib.parse.urlencode(
    {"$filter": "SpatialDim eq 'USA'"}
)
WORLD_BANK_URL = "https://api.worldbank.org/v2/country/USA/indicator/{}?format=json&per_page=200"
BTS_URL = "https://data.bts.gov/resource/neuq-kfdt.json?$limit=50000"
KILOMETERS_PER_MILE = 1.609344

PAGES = {
    "ilostat": "https://ilostat.ilo.org/data/",
    "who": "https://www.who.int/data/gho",
    "worldbank": "https://data.worldbank.org/country/united-states",
    "bts": "https://data.bts.gov/d/neuq-kfdt",
} | federal.PAGES | surveys.PAGES | earthdata.PAGES


def url_for(spec: dict) -> str:
    kind = spec["kind"]
    if kind == "bts":
        return BTS_URL
    return {"ilostat": ILO_URL, "who": WHO_URL, "worldbank": WORLD_BANK_URL}[kind].format(
        spec["code"]
    )


def path_for(spec: dict, root: Path) -> Path:
    if spec["kind"] == "bts":
        return root / "bts" / "pocket_guide.json"
    suffix = "csv" if spec["kind"] == "ilostat" else "json"
    return root / "series" / spec["kind"] / f"{spec['code']}.{suffix}"


def fetch(spec: dict, root: Path) -> None:
    if spec["kind"] in federal.PAGES:
        return federal.fetch(spec, root)
    if spec["kind"] in surveys.PAGES:
        return surveys.fetch(spec, root)
    if spec["kind"] in earthdata.PAGES:
        return earthdata.fetch(spec, root)
    url = url_for(spec)
    content = download(url)
    path = path_for(spec, root)
    if not _parse(spec, content):
        raise ValueError(f"{spec['kind']} returned no U.S. values")
    path.parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path.parent, path.name, content, url)


def rows(spec: dict, root: Path) -> list[dict]:
    """Return {year, value, dimensions} records from the saved file.

    The current year and later are left out: some services publish projections.
    """

    if spec["kind"] in federal.PAGES:
        records = federal.rows(spec, root)
    elif spec["kind"] in surveys.PAGES:
        records = surveys.rows(spec, root)
    elif spec["kind"] in earthdata.PAGES:
        records = earthdata.rows(spec, root)
    else:
        records = _parse(spec, path_for(spec, root).read_bytes())
    return [r for r in records if 2000 <= r["year"] < date.today().year]


def _parse(spec: dict, content: bytes) -> list[dict]:
    return {"ilostat": _ilostat, "who": _who, "worldbank": _world_bank, "bts": _bts}[
        spec["kind"]
    ](spec, content)


def _record(year, value, dimensions=None) -> dict:
    return {"year": int(year), "value": str(value), "dimensions": dimensions or {}}


def _ilostat(spec: dict, content: bytes) -> list[dict]:
    records = []
    for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig"))):
        if not row.get("obs_value"):
            continue
        dimensions = {}
        sex = row.get("sex.label", "")
        if sex and sex != "Total":
            dimensions["Sex"] = sex
        for column in ("classif1.label", "classif2.label"):
            name, _, value = row.get(column, "").partition(": ")
            # "15+" is the headline age group of the youth and adult breakdown.
            if value and value != "Total" and not (value == "15+" and "Youth" in name):
                dimensions[name.split(" (")[0]] = value
        records.append(_record(row["time"], row["obs_value"], dimensions))
    return records


def _who(spec: dict, content: bytes) -> list[dict]:
    records = []
    for row in json.loads(content).get("value", []):
        if row.get("NumericValue") is None or row.get("TimeDimType") != "YEAR":
            continue
        dimensions = {}
        for number in (1, 2, 3):
            kind, code = row.get(f"Dim{number}Type"), row.get(f"Dim{number}")
            if not code or code.endswith(("_BTSX", "_TOTL", "_TOTAL")):
                continue
            value = code.removeprefix(f"{kind}_")
            if kind == "SEX":
                dimensions["Sex"] = {"MLE": "Male", "FMLE": "Female"}.get(value, value)
            else:
                dimensions[kind.title()] = value
        records.append(_record(row["TimeDim"], row["NumericValue"], dimensions))
    return records


def _world_bank(spec: dict, content: bytes) -> list[dict]:
    payload = json.loads(content)
    if len(payload) < 2:
        return []
    return [_record(r["date"], r["value"]) for r in payload[1] or [] if r["value"] is not None]


def _bts(spec: dict, content: bytes) -> list[dict]:
    """Freight weight by mode, or passenger travel converted to kilometres."""

    records = []
    for row in json.loads(content):
        if row.get("statistic_short_name") != spec["code"] or not row.get("val"):
            continue
        year, value = row["year"][:4], float(row["val"])
        mode = row.get("trans_mode_display", "")
        if spec["code"] == "Passenger-Miles":
            dimensions = {"Passenger-mode": row.get("stat_display") or mode}
            value = round(value * KILOMETERS_PER_MILE, 1)
        else:
            dimensions = {} if mode == "Total" else {"Freight-mode": mode}
        records.append(_record(year, value, dimensions))
    return records
