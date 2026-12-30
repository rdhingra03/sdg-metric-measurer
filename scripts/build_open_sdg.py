#!/usr/bin/env python3
"""Build Open SDG data and metadata for every indicator from saved files only.

Three sources are kept as separate series and never spliced together: the
project's U.S. federal pipelines, the UN SDG database, and the archived
sdg.data.gov data. No network access happens here.
"""

from __future__ import annotations

import csv
import gzip
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdg_pipeline.registry import read_framework  # noqa: E402

BASELINE = ROOT / "baseline" / "sdg-data-usa"
FEDERAL, UN, ARCHIVE = "U.S. federal", "UN SDG database", "Former sdg.data.gov"


def number(text: str) -> str | None:
    """Return ``text`` if it is a finite number, otherwise None."""

    try:
        return text.strip() if Decimal(text.strip()).is_finite() else None
    except (InvalidOperation, AttributeError):
        return None


def column_name(name: str) -> str:
    """Give the same breakdown one column name across all three sources."""

    name = " ".join(name.replace("_", " ").split()).lower()
    name = {"disability": "disability status"}.get(name, name)
    return name[:1].upper() + name[1:]


def row(year, series, value, unit="", dimensions=None):
    return {
        "Year": int(year),
        "Series": series,
        "Units": unit,
        "dims": {k: v for k, v in (dimensions or {}).items() if v},
        "Value": value,
    }


def yaml_scalar(text: str, key: str) -> str:
    """Read one top-level text value from the simple YAML used upstream."""

    lines = text.lstrip("\ufeff").splitlines()
    for index, line in enumerate(lines):
        if not line.startswith(f"{key}:"):
            continue
        parts = [line[len(key) + 1 :].strip()]
        for following in lines[index + 1 :]:
            if not following.startswith(" "):
                break
            parts.append(following.strip())
        if parts[0] in (">", ">-", "|", "|-"):
            parts = parts[1:]
        return " ".join(p for p in parts if p).strip("'\" ")
    return ""


def federal_rows(indicator_id: str, sources: list, warnings: set) -> list:
    path = ROOT / "data_processed" / "standardized" / f"sdg_{indicator_id.replace('.', '_')}.csv"
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for record in csv.DictReader(stream):
            series = f"{FEDERAL}: {record['indicator_title']}"
            dimensions = {
                column_name(k): str(v)
                for k, v in json.loads(record["disaggregation"] or "{}").items()
            }
            if (value := number(record["value"])) is None:
                continue
            rows.append(row(record["year"], series, value, record["unit"], dimensions))
            sources.append((series, record["source_organization"], record["source_url"]))
            if record["data_warning"]:
                warnings.add(record["data_warning"])
    return rows


def un_rows(indicator_id: str, sources: list, skipped: Counter) -> list:
    path = ROOT / "source_data" / "unsd" / f"{indicator_id}.json.gz"
    pages = json.loads(gzip.decompress(path.read_bytes()))
    labels, records = {}, []
    for page in pages:
        for group in page["attributes"] + page["dimensions"]:
            for code in group["codes"]:
                labels[group["id"], code["code"]] = code["description"]
        records += page["data"]
    codes_by_description = defaultdict(set)
    for record in records:
        codes_by_description[record["seriesDescription"]].add(record["series"])
    rows = []
    for record in records:
        if (value := number(str(record["value"]))) is None:
            skipped["not numeric (UN)"] += 1
            continue
        description = record["seriesDescription"]
        if len(codes_by_description[description]) > 1:
            description += f" ({record['series']})"
        series = f"{UN}: {description}"
        unit = record["attributes"].get("Units", "")
        dimensions = {
            column_name(k): labels.get((k, v), v)
            for k, v in record["dimensions"].items()
            if k != "Reporting Type"
        }
        rows.append(
            row(record["timePeriodStart"], series, value, labels.get(("Units", unit), unit), dimensions)
        )
        sources.append((series, record["source"] or UN, "https://unstats.un.org/sdgs/dataportal"))
    return rows


def archive_rows(indicator_id: str, sources: list, skipped: Counter) -> list:
    stem = indicator_id.replace(".", "-")
    path = BASELINE / "data" / f"indicator_{stem}.csv"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig")
    records = list(csv.DictReader(text.splitlines()))
    values = {(r.get("Value") or "").strip() for r in records}
    if text.split() == ["Year,Value", "2015,0"] or values == {"-1"}:
        return []
    config_path = BASELINE / "indicator-config" / f"{stem}.yml"
    config = config_path.read_text(encoding="utf-8-sig") if config_path.exists() else ""
    title = (
        yaml_scalar(config, "indicator_available")
        or yaml_scalar(config, "graph_title")
        or f"indicator {indicator_id}"
    )
    rows = []
    for record in records:
        value = number((record.get("Value") or "").replace(",", ""))
        year = (record.get("Year") or "").strip()
        if value is None or not re.fullmatch(r"\d{4}", year):
            skipped["not numeric or not annual (archive)"] += 1
            continue
        series, unit, dimensions = f"{ARCHIVE}: {title}", "", {}
        for key, cell in record.items():
            cell = (cell or "").strip()
            if key in ("Year", "Value", None) or not cell:
                continue
            if key.strip().lower() == "series":
                series += f" – {cell}"
            elif key.strip().lower() == "units":
                unit = cell
            else:
                dimensions[column_name(key) or "Group"] = cell
        rows.append(row(year, series, value, unit, dimensions))
        sources.append((series, yaml_scalar(config, "source_organisation_1") or ARCHIVE, ""))
    return rows


def deduplicate(rows: list, skipped: Counter) -> list:
    """Drop repeats; withhold observations whose copies disagree."""

    groups = defaultdict(list)
    for item in rows:
        key = (item["Year"], item["Series"], item["Units"], tuple(sorted(item["dims"].items())))
        groups[key].append(item)
    kept = []
    for copies in groups.values():
        if len({Decimal(c["Value"]) for c in copies}) == 1:
            kept.append(copies[0])
        else:
            skipped["conflicting duplicates"] += len(copies)
    return kept


def write_data(path: Path, rows: list) -> None:
    dimensions = sorted({name for item in rows for name in item["dims"]})
    units = ["Units"] if any(item["Units"] for item in rows) else []
    fields = ["Year", "Series", *units, *dimensions, "Value"]
    order = {FEDERAL: 0, UN: 1, ARCHIVE: 2}
    rows.sort(
        key=lambda r: (order[r["Series"].split(":")[0]], r["Series"], r["Units"], sorted(r["dims"].items()), r["Year"])
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for item in rows:
            writer.writerow({**item, **item["dims"]})


def write_json(path: Path, content: dict) -> None:
    """Write JSON, which is also valid YAML, for Open SDG metadata."""

    path.write_text(json.dumps(content, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def build(output: Path) -> list:
    framework = read_framework(ROOT / "source_data" / "un_framework" / "framework.xlsx")
    # Clear files but keep folders: synced drives can refuse to remove them.
    for name in ("data", "meta", "indicator-config", "meta-sources"):
        (output / name).mkdir(parents=True, exist_ok=True)
        for stale in (output / name).iterdir():
            stale.unlink()
    coverage, skipped = [], Counter()
    for record in framework:
        indicator_id = record["indicator_id"]
        stem = indicator_id.replace(".", "-")
        sources, warnings = [], set()
        rows = (
            federal_rows(indicator_id, sources, warnings)
            + un_rows(indicator_id, sources, skipped)
            + archive_rows(indicator_id, sources, skipped)
        )
        rows = deduplicate(rows, skipped)
        latest = {
            kind: max((r["Year"] for r in rows if r["Series"].startswith(kind + ":")), default="")
            for kind in (FEDERAL, UN, ARCHIVE)
        }
        if rows:
            write_data(output / "data" / f"indicator_{stem}.csv", rows)
        for folder, suffixes in (("meta", (".md", ".yml")), ("indicator-config", (".yml",))):
            for suffix in suffixes:
                source = BASELINE / folder / f"{stem}{suffix}"
                if source.exists():
                    shutil.copyfile(source, output / folder / source.name)
        published = {r["Series"] for r in rows}
        write_json(
            output / "meta-sources" / f"{stem}.yml",
            {
                "indicator_number": indicator_id,
                "indicator_name": record["name"],
                "reporting_status": "complete" if rows else "notstarted",
                "data_sources": [
                    {"series": s, "organisation": o, "url": u}
                    for s, o, u in sorted(set(sources))
                    if s in published
                ],
                "data_footnote": " ".join(sorted(warnings)),
            },
        )
        coverage.append(
            {
                **{k: record[k] for k in ("indicator_id", "goal", "target", "name", "unsd_code", "same_as")},
                "observations": len(rows),
                "latest_year_us_federal": latest[FEDERAL],
                "latest_year_un": latest[UN],
                "latest_year_archive": latest[ARCHIVE],
            }
        )
    with (ROOT / "metadata" / "indicator_registry.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(coverage[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(coverage)
    print("Not published:", dict(skipped))
    return coverage


def main() -> None:
    coverage = build(ROOT / "open_sdg")
    have = [c for c in coverage if c["observations"]]
    newest = [max(y for y in (c["latest_year_us_federal"], c["latest_year_un"], c["latest_year_archive"]) if y != "") for c in have]
    print(f"Listed {len(coverage)}; with data {len(have)}; observations {sum(c['observations'] for c in coverage)}")
    print(f"Latest 2022 or later: {sum(y >= 2022 for y in newest)}; 2024 or later: {sum(y >= 2024 for y in newest)}")
    print("By source:", {k: sum(c[k] != "" for c in coverage) for k in ("latest_year_us_federal", "latest_year_un", "latest_year_archive")})


if __name__ == "__main__":
    main()
