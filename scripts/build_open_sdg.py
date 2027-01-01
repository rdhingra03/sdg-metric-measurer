#!/usr/bin/env python3
"""Build Open SDG data and metadata for every indicator from saved files only.

Each source is its own series and sources are never spliced. The series listed
first for an indicator is chosen in this order: a U.S. federal (primary) source,
then a documented alternative, then the archived sdg.data.gov data. A new source
replaces the archived data as first choice only if it agrees with it. UN values
are kept for reference. No network access happens here.
"""

from __future__ import annotations

import csv
import gzip
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdg_pipeline import connectors, series, tables  # noqa: E402
from sdg_pipeline.metadata import load_us_metadata  # noqa: E402
from sdg_pipeline.registry import read_framework  # noqa: E402

BASELINE = ROOT / "baseline" / "sdg-data-usa"
FEDERAL, UN, ARCHIVE = "U.S. federal", "UN SDG database", "Former sdg.data.gov"
ALTERNATIVE = "Alternative source"
KINDS = (FEDERAL, ALTERNATIVE, ARCHIVE, UN)
NAMES = {FEDERAL: "primary", ALTERNATIVE: "alternative", ARCHIVE: "historic", UN: "UN reference"}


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
        "dims": {k: str(v).strip() for k, v in (dimensions or {}).items() if str(v or "").strip()},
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
    # In the yes/no indicators -1 is the former site's code for "not available".
    not_available = "-1" if values <= {"-1", "0", "1"} else None
    config_path = BASELINE / "indicator-config" / f"{stem}.yml"
    config = config_path.read_text(encoding="utf-8-sig") if config_path.exists() else ""
    title = (
        yaml_scalar(config, "indicator_available")
        or yaml_scalar(config, "graph_title")
        or f"indicator {indicator_id}"
    )
    rows = []
    for record in records:
        if not_available and (record.get("Value") or "").strip() == not_available:
            skipped["marked not available (archive)"] += 1
            continue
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


def archived_values(indicator_id: str, row_filter: dict) -> dict[int, str]:
    """Return the archived figures that a connector should reproduce."""

    path = BASELINE / "data" / f"indicator_{indicator_id.replace('.', '-')}.csv"
    if not path.exists():
        return {}
    records = list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines()))
    values = {
        int(r["Year"]): r["Value"]
        for r in records
        if all((r.get(k) or "") == v for k, v in row_filter.items())
        and re.fullmatch(r"\d{4}", r["Year"])
        and number(r["Value"].replace(",", ""))
    }
    return {} if values == {2015: "0"} else values


def connector_rows(indicator_id: str, specs: list, sources: list) -> tuple[list, dict]:
    """Return rows from saved connector snapshots and how each one compares."""

    rows, results = [], {}
    for spec in (s for s in specs if s["indicator"] == indicator_id):
        kind = FEDERAL if spec["role"] == "primary" else ALTERNATIVE
        try:
            values = connectors.compute(spec, ROOT / "source_data")
        except (OSError, KeyError, ValueError, IndexError) as error:
            results[kind] = {"usable": False, "note": f"unavailable ({type(error).__name__})"}
            continue
        if not values:
            results[kind] = {"usable": False, "note": "unavailable (no values)"}
            continue
        history = archived_values(indicator_id, spec["history"])
        agree, overlap = connectors.compare(values, history)
        if not history:
            usable, note = True, "no history to compare"
        elif comparable(agree, overlap):
            usable, note = True, f"agrees with history ({agree} of {overlap} years)"
        else:
            usable, note = False, f"differs from history ({agree} of {overlap} years agree)"
        if (seen := results.get(kind)) and not seen["usable"]:
            usable, note = False, seen["note"]
        elif seen and seen["usable"] and not usable:
            note = f"{spec.get('dimensions', {})}: {note}"
        results[kind] = {"usable": usable, "note": note}
        series = f"{kind}: {spec['label']}"
        dims = spec.get("dimensions")
        rows += [row(y, series, str(v), spec["unit"], dims) for y, v in values.items()]
        url = tables.SOURCE_PAGES.get(spec["kind"]) or {
            "bea": connectors.BEA_URL,
            "eia": "https://www.eia.gov/totalenergy/data/monthly/",
            "bls": connectors.BLS_URL.format(2),
            "worldbank": connectors.WORLD_BANK_URL.format(spec["codes"][0]) if spec["kind"] == "worldbank" else "",
            "fbi": "https://cde.ucr.cjis.gov/",
            "nass": "https://quickstats.nass.usda.gov/",
        }.get(spec["kind"])
        sources.append((series, spec["label"], url))
    return rows, results


def series_rows(indicator_id: str, specs: list, sources: list, results: dict) -> list:
    """Return rows for the extra series of one indicator.

    They sit beside the original data. One leads only where there is no
    original data, or where it is the documented U.S. source.
    """

    rows = []
    has_history = bool(archived_values(indicator_id, {}))
    for spec in (s for s in specs if s["indicator"] == indicator_id):
        kind = FEDERAL if spec["role"] == "primary" else ALTERNATIVE
        try:
            records = series.rows(spec, ROOT / "source_data")
        except (OSError, KeyError, ValueError):
            continue
        if not records:
            continue
        label = f"{kind}: {spec['label']}"
        rows += [
            row(r["year"], label, r["value"], spec["unit"], r["dimensions"]) for r in records
        ]
        sources.append((label, spec["label"], series.PAGES[spec["kind"]]))
        usable = kind == FEDERAL or not has_history
        note = "added series" if usable else "added series, not compared with the original"
        results.setdefault(kind, {"usable": usable, "note": note})
    return rows


def leading_series(indicator_id: str, specs: list, rows: list) -> str:
    """The stand-in series marked to be shown first, if it is the newer one.

    It measures something a little different from the original, so it is named a
    stand-in and the original stays in the series menu.
    """

    archived = max((r["Year"] for r in rows if kind_of(r) == ARCHIVE), default=0)
    for spec in specs:
        if spec["indicator"] != indicator_id or not spec.get("lead"):
            continue
        kind = FEDERAL if spec["role"] == "primary" else ALTERNATIVE
        label = f"{kind}: {spec['label']}"
        if any(r["Series"] == label and r["Year"] > archived for r in rows):
            return label
    return ""


def comparable(agree: int, overlap: int) -> bool:
    return overlap >= 3 and agree >= 0.8 * overlap


def select(latest: dict, results: dict) -> str | None:
    """Pick the source kind to list first, from the latest year of each.

    A new source is passed over if it disagrees with the archive or ends
    earlier than the archive does.
    """

    historic = latest.get(ARCHIVE)
    for kind in (FEDERAL, ALTERNATIVE):
        if (
            latest.get(kind)
            and results.get(kind, {}).get("usable", True)
            and (not historic or latest[kind] >= historic)
        ):
            return kind
    for kind in (ARCHIVE, UN):
        if latest.get(kind):
            return kind
    return None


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


def write_data(path: Path, rows: list, selected: str, lead: str = "") -> None:
    dimensions = sorted({name for item in rows for name in item["dims"]})
    units = ["Units"] if any(item["Units"] for item in rows) else []
    fields = ["Year", "Series", *units, *dimensions, "Value"]
    rows.sort(
        key=lambda r: (
            r["Series"] != lead,
            kind_of(r) != selected,
            KINDS.index(kind_of(r)),
            r["Series"],
            r["Units"],
            sorted(r["dims"].items()),
            r["Year"],
        )
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for item in rows:
            writer.writerow({**item, **item["dims"]})


def kind_of(item: dict) -> str:
    return item["Series"].split(":")[0]


def write_json(path: Path, content: dict) -> None:
    """Write JSON, which is also valid YAML, for Open SDG metadata."""

    path.write_text(json.dumps(content, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def source_fields(rows: list, sources: list, selected: str) -> dict:
    """Return Open SDG source_* fields, listing the first-choice source first."""

    published = {r["Series"] for r in rows}
    entries = {}
    order = sorted(set(sources), key=lambda s: (s[0].split(":")[0] != selected,
                                                KINDS.index(s[0].split(":")[0]), s))
    for series, organisation, url in order:
        if series not in published:
            continue
        kind = series.split(":")[0]
        if kind == UN:  # one entry, not one per UN series and reporting agency
            organisation = "United Nations SDG database (reference)"
        entries.setdefault((kind, organisation, url), kind)
    fields = {}
    for index, ((kind, organisation, url), _) in enumerate(entries.items(), start=1):
        fields.update({
            f"source_active_{index}": True,
            f"source_organisation_{index}": organisation,
            f"source_url_{index}": url,
            f"source_url_text_{index}": url,
            f"source_title_{index}": kind,
        })
    return fields


# Status statements in the former site's text that are no longer true or dated.
OUTDATED = re.compile(
    r"[^.\n]*(?:subgroup has not (?:yet )?identifi?e?d a data source"
    r"|were last published in \d{4}; a release date"
    r"|Annual data for \d{4} will be available)[^.\n]*\.?\s*",
    re.IGNORECASE,
)


def current_text(upstream: dict) -> dict:
    """Drop dated status sentences from the former site's metadata."""

    cleaned = {}
    for key, value in upstream.items():
        if isinstance(value, str) and OUTDATED.search(value):
            value = OUTDATED.sub("", value).strip()
            if not value:
                continue
        cleaned[key] = value
    return cleaned


def currency_note(rows: list, selected: str) -> str:
    """Say which source is listed first and how recent it is."""

    mine = [r for r in rows if kind_of(r) == selected]
    if not mine:
        return ""
    newest = max(r["Year"] for r in rows)
    note = f"Shown first: {selected}, through {max(r['Year'] for r in mine)}."
    if newest > max(r["Year"] for r in mine):
        note += f" Another series on this page runs to {newest}."
    return note + (
        " Descriptive text was carried over from the former sdg.data.gov"
        " and may be out of date."
    )


def write_metadata(output: Path, record: dict, rows: list, sources: list,
                   warnings: set, selected: str) -> None:
    """Write one Open SDG metadata file and one indicator-config file."""

    indicator_id = record["indicator_id"]
    stem = indicator_id.replace(".", "-")
    upstream = load_us_metadata(BASELINE, indicator_id)
    config_path = BASELINE / "indicator-config" / f"{stem}.yml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8-sig")) if config_path.exists() else {}
    status = "complete" if rows else "notstarted"
    common = {"indicator_number": indicator_id, "indicator_name": record["name"],
              "reporting_status": status}

    meta = {k: v for k, v in current_text(upstream).items() if not k.startswith("source_")}
    meta.update(common)
    meta.update({"sdg_goal": str(record["goal"]), "target_id": str(record["target"]),
                 "published": True})
    meta.update(source_fields(rows, sources, selected))
    write_json(output / "meta" / f"{stem}.yml", meta)

    config = dict(config or {})
    config.update(common)
    config.update({
        "graph_title": config.get("indicator_available") or record["name"],
        "graph_type": config.get("graph_type") or "line",
        "data_non_statistical": False,
        "data_footnote": " ".join([*sorted(warnings), currency_note(rows, selected)]).strip(),
    })
    write_json(output / "indicator-config" / f"{stem}.yml", config)


def copy_site_config(output: Path) -> None:
    """Copy the files sdg-build needs beside data/ and meta/."""

    shutil.copytree(BASELINE / "site-config", output, dirs_exist_ok=True)
    shutil.copyfile(BASELINE / "LICENSE", output / "LICENSE")


def build(output: Path) -> list:
    framework = read_framework(ROOT / "source_data" / "un_framework" / "framework.xlsx")
    # Clear files but keep folders: synced drives can refuse to remove them.
    for name in ("data", "meta", "indicator-config"):
        (output / name).mkdir(parents=True, exist_ok=True)
        for stale in (output / name).iterdir():
            stale.unlink()
    copy_site_config(output)
    coverage, skipped, statuses = [], Counter(), []
    specs = json.loads((ROOT / "metadata" / "connectors.json").read_text(encoding="utf-8"))
    series_specs = json.loads((ROOT / "metadata" / "series_sources.json").read_text(encoding="utf-8"))
    for record in framework:
        indicator_id = record["indicator_id"]
        stem = indicator_id.replace(".", "-")
        sources, warnings = [], set()
        extra, results = connector_rows(indicator_id, specs, sources)
        rows = (
            federal_rows(indicator_id, sources, warnings)
            + extra
            + series_rows(indicator_id, series_specs, sources, results)
            + un_rows(indicator_id, sources, skipped)
            + archive_rows(indicator_id, sources, skipped)
        )
        rows = deduplicate(rows, skipped)
        latest = {
            kind: max((r["Year"] for r in rows if kind_of(r) == kind), default="")
            for kind in KINDS
        }
        lead = leading_series(indicator_id, series_specs, rows)
        selected = lead.split(":")[0] if lead else select(latest, results)
        if rows:
            write_data(output / "data" / f"indicator_{stem}.csv", rows, selected, lead)
        statuses.append(
            {
                "indicator_id": indicator_id,
                "selected_source": NAMES.get(selected, "none"),
                "selected_latest_year": latest.get(selected, ""),
                "historic_latest_year": latest[ARCHIVE],
                "primary_result": results.get(FEDERAL, {}).get(
                    "note", "project pipeline" if latest[FEDERAL] else "not connected"
                ),
                "alternative_result": results.get(ALTERNATIVE, {}).get("note", "not connected"),
                "needs_review": "yes" if any(
                    not r["usable"] and not r["note"].startswith("added series") for r in results.values()
                ) else "",
            }
        )
        write_metadata(output, record, rows, sources, warnings, selected)
        coverage.append(
            {
                **{k: record[k] for k in ("indicator_id", "goal", "target", "name", "unsd_code", "same_as")},
                "observations": len(rows),
                "latest_year_us_federal": latest[FEDERAL],
                "latest_year_alternative": latest[ALTERNATIVE],
                "latest_year_un": latest[UN],
                "latest_year_archive": latest[ARCHIVE],
            }
        )
    with (ROOT / "metadata" / "indicator_registry.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(coverage[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(coverage)
    with (ROOT / "metadata" / "update_status.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(statuses[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(statuses)
    print("First-choice source:", dict(Counter(s["selected_source"] for s in statuses)))
    print("Flagged for review:", sum(s["needs_review"] == "yes" for s in statuses))
    print("Not published:", dict(skipped))
    return coverage


def write_gaps(coverage: list, path: Path) -> None:
    """List indicators with no data, or none newer than three years ago."""

    cutoff = date.today().year - 2
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["indicator_id", "name", "latest_year"])
        for item in coverage:
            years = [v for k, v in item.items() if k.startswith("latest_year_") and v != ""]
            if not years or max(years) < cutoff:
                writer.writerow([item["indicator_id"], item["name"], max(years, default="")])


def main() -> None:
    coverage = build(ROOT / "open_sdg")
    write_gaps(coverage, ROOT / "metadata" / "data_gaps.csv")
    have = [c for c in coverage if c["observations"]]
    columns = [k for k in coverage[0] if k.startswith("latest_year_")]
    newest = [max(c[k] for k in columns if c[k] != "") for c in have]
    print(f"Listed {len(coverage)}; with data {len(have)}; observations {sum(c['observations'] for c in coverage)}")
    print(f"Latest 2022 or later: {sum(y >= 2022 for y in newest)}; 2024 or later: {sum(y >= 2024 for y in newest)}")
    print("By source:", {k: sum(c[k] != "" for c in coverage) for k in columns})


if __name__ == "__main__":
    main()
