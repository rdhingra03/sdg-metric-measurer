"""Fetch and compute the sources listed in metadata/connectors.json.

``fetch_*`` functions only download and save. ``compute`` only reads the saved
files. A failed download leaves the previous snapshot in place.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from . import tables
from .browser import get_json
from .snapshot import USER_AGENT, download, save_snapshot

BEA_URL = "https://apps.bea.gov/national/Release/TXT/NipaDataA.txt"
BLS_URL = "https://api.bls.gov/publicAPI/v{}/timeseries/data/"
WORLD_BANK_URL = "https://api.worldbank.org/v2/country/USA/indicator/{}?format=json&per_page=200"
FBI_URL = "https://api.usa.gov/crime/fbi/cde/{}?from=01-2000&to=12-{}"
NASS_URL = "https://quickstats.nass.usda.gov/api/api_GET/"
EIA_URL = "https://api.eia.gov/v2/total-energy/data/"


def fetch_bea(codes: set[str], root: Path) -> None:
    """Save the annual rows for ``codes`` from BEA's open NIPA flat file."""

    lines = download(BEA_URL).decode("latin-1").splitlines()
    kept = [lines[0]] + [line for line in lines[1:] if line.split(",", 1)[0] in codes]
    missing = codes - {line.split(",", 1)[0] for line in kept[1:]}
    if missing:
        raise ValueError(f"BEA file lacks series {sorted(missing)}")
    content = ("\n".join(kept) + "\n").encode("utf-8")
    save_snapshot(root / "bea", "nipa_annual_extract.csv", content, BEA_URL)


def fetch_bls(codes: list[str], start_year: int, root: Path) -> None:
    """Save BLS time series. A key in BLS_API_KEY is sent but never stored."""

    key = os.environ.get("BLS_API_KEY", "").strip()
    version, span = (2, 20) if key else (1, 10)
    url = BLS_URL.format(version)
    collected: dict[str, dict] = {code: {} for code in codes}
    for first in range(start_year, date.today().year + 1, span):
        body = {
            "seriesid": codes,
            "startyear": str(first),
            "endyear": str(min(first + span - 1, date.today().year)),
        }
        if key:
            body |= {"registrationkey": key, "annualaverage": True}
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            payload = json.load(response)
        if payload.get("status") != "REQUEST_SUCCEEDED":
            # The message may echo the request, so it is not repeated here.
            raise ValueError("BLS did not accept the request")
        for series in payload["Results"]["series"]:
            for item in series["data"]:
                collected[series["seriesID"]][f"{item['year']}-{item['period']}"] = item["value"]
    empty = [code for code, values in collected.items() if not values]
    if empty:
        raise ValueError(f"BLS returned no data for {empty}")
    content = json.dumps(collected, indent=0, sort_keys=True).encode()
    save_snapshot(root / "bls", "series.json", content, url)


def _required_key(name: str) -> str:
    key = os.environ.get(name, "").strip()
    if not key:
        raise ValueError(f"{name} is not set")
    return key


def fetch_fbi(path: str, root: Path) -> None:
    """Save one FBI Crime Data Explorer monthly series. Needs GSA_API_KEY."""

    url = FBI_URL.format(path, date.today().year)
    if path.startswith("nibrs/"):
        url += "&type=counts"
    content = download(f"{url}&API_KEY={_required_key('GSA_API_KEY')}")
    if not json.loads(content).get("offenses", {}).get("actuals"):
        raise ValueError("FBI returned no counts")
    save_snapshot(root / "fbi", f"{path.rsplit('/', 1)[-1]}.json", content, url)


def fetch_nass(description: str, root: Path) -> None:
    """Save national totals for one NASS Quick Stats item. Needs NASS_API_KEY."""

    query = {"short_desc": description, "agg_level_desc": "NATIONAL",
             "domain_desc": "TOTAL", "format": "JSON"}
    url = f"{NASS_URL}?{urllib.parse.urlencode(query)}"
    content = download(f"{url}&key={_required_key('NASS_API_KEY')}")
    if not json.loads(content).get("data"):
        raise ValueError("NASS returned no rows")
    save_snapshot(root / "nass", "irrigation_water.json", content, url)


def fetch_eia(codes: list[str], root: Path) -> None:
    """Save annual Monthly Energy Review series. Needs EIA_API_KEY and a browser."""

    query = [("frequency", "annual"), ("data[0]", "value"), ("length", "5000")]
    query += [("facets[msn][]", code) for code in codes]
    url = f"{EIA_URL}?{urllib.parse.urlencode(query)}"
    reply = get_json(f"{url}&api_key={_required_key('EIA_API_KEY')}")
    # Only the rows are kept: the reply's "request" block repeats the key.
    rows = (reply.get("response") or {}).get("data") or []
    missing = set(codes) - {r.get("msn") for r in rows}
    if missing:
        raise ValueError(f"EIA returned no rows for {sorted(missing)}")
    rows.sort(key=lambda r: (r["msn"], r["period"]))
    content = json.dumps(rows, indent=0, sort_keys=True).encode()
    save_snapshot(root / "eia", "total_energy_annual.json", content, url)


def fetch_world_bank(code: str, root: Path) -> None:
    url = WORLD_BANK_URL.format(code)
    content = download(url)
    payload = json.loads(content)
    if len(payload) < 2 or not any(r["value"] is not None for r in payload[1] or []):
        raise ValueError("World Bank returned no values")
    save_snapshot(root / "worldbank", f"{code}.json", content, url)


def _annual_bls(values: dict[str, str]) -> dict[int, float]:
    """Use the published annual figure, else the mean of all twelve months."""

    annual, months = {}, {}
    for period, text in values.items():
        year, code = period.split("-")
        try:
            value = float(text)
        except ValueError:
            continue
        if code in ("M13", "A01", "Q05"):
            annual[int(year)] = value
        elif code.startswith("M"):
            months.setdefault(int(year), []).append(value)
    for year, items in months.items():
        if year not in annual and len(items) == 12:
            annual[year] = sum(items) / 12
    return annual


def _series(spec: dict, root: Path) -> list[dict[int, float]]:
    kind = spec["kind"]
    if (series := tables.read(spec, root)) is not None:
        if "bea_codes" in spec:
            series += _series({"kind": "bea", "codes": spec["bea_codes"]}, root)
        return series
    if kind == "eia":
        saved = json.loads((root / "eia" / "total_energy_annual.json").read_bytes())
        table = {code: {} for code in spec["codes"]}
        for item in saved:
            # Years without a figure carry text such as "Not Available".
            if item["msn"] in table and re.fullmatch(r"-?\d+(\.\d+)?", str(item["value"])):
                table[item["msn"]][int(item["period"])] = float(item["value"])
        series = [table[code] for code in spec["codes"]]
        if "bea_codes" in spec:
            series += _series({"kind": "bea", "codes": spec["bea_codes"]}, root)
        return series
    if kind == "bea":
        path = root / "bea" / "nipa_annual_extract.csv"
        table = {code: {} for code in spec["codes"]}
        for row in csv.reader(io.StringIO(path.read_text(encoding="utf-8"))):
            if row[0] in table:
                table[row[0]][int(row[1])] = float(row[2].replace(",", ""))
        return [table[code] for code in spec["codes"]]
    if kind == "bls":
        saved = json.loads((root / "bls" / "series.json").read_text(encoding="utf-8"))
        return [_annual_bls(saved[code]) for code in spec["codes"]]
    if kind == "worldbank":
        path = root / "worldbank" / f"{spec['codes'][0]}.json"
        rows = json.loads(path.read_bytes())[1]
        return [{int(r["date"]): float(r["value"]) for r in rows if r["value"] is not None}]
    if kind == "fbi":
        counts, population = {}, {}
        for code in spec["codes"]:
            saved = json.loads((root / "fbi" / f"{code.rsplit('/', 1)[-1]}.json").read_bytes())
            monthly = saved["offenses"]["actuals"]["United States Offenses"]
            covered = saved["populations"]["participated_population"]["United States"]
            for year, total in _whole_years(monthly).items():
                counts[year] = counts.get(year, 0) + total
            population = {y: t / 12 for y, t in _whole_years(covered).items()}
        return [counts, population]
    if kind == "nass":
        saved = json.loads((root / "nass" / "irrigation_water.json").read_bytes())
        return [{int(r["year"]): float(r["Value"].replace(",", "")) for r in saved["data"]}]
    raise ValueError(f"unknown connector kind {kind}")


def _whole_years(monthly: dict) -> dict[int, float]:
    """Sum "MM-YYYY" values, keeping only years with all twelve months."""

    years: dict[int, list] = {}
    for period, value in monthly.items():
        if value is not None:
            years.setdefault(int(period[-4:]), []).append(value)
    # The current year is still being reported, whatever months are listed.
    return {
        year: sum(values)
        for year, values in years.items()
        if len(values) == 12 and year < date.today().year
    }


def compute(spec: dict, root: Path) -> dict[int, float]:
    """Return {year: value} for one connector from its saved snapshot."""

    series = _series(spec, root)
    first, calc = series[0], spec["calc"]
    if calc == "value":
        result = dict(first)
    elif calc == "growth":
        result = {
            y: (v / first[y - 1] - 1) * 100 for y, v in first.items() if first.get(y - 1)
        }
    elif calc in ("ratio", "ratio_pct", "per_100k"):
        factor = {"ratio": 1, "ratio_pct": 100, "per_100k": 100_000}[calc]
        result = {
            y: factor * v / series[1][y] for y, v in first.items() if series[1].get(y)
        }
    else:
        raise ValueError(f"unknown calculation {calc}")
    return {
        y: round(v * spec.get("scale", 1), 6) for y, v in sorted(result.items()) if y >= 2000
    }


def compare(values: dict[int, float], history: dict[int, str]) -> tuple[int, int]:
    """Return (years agreeing, years overlapping) against archived text values.

    A year agrees when the gap is within 2 percent, or within the rounding of
    the archived figure.
    """

    overlap = sorted(set(values) & set(history))
    agree = 0
    for year in overlap:
        text = history[year].replace(",", "")
        old = float(text)
        decimals = len(text.split(".")[1]) if "." in text else 0
        if abs(values[year] - old) <= max(0.02 * abs(old), 1.5 * 10**-decimals):
            agree += 1
    return agree, len(overlap)
