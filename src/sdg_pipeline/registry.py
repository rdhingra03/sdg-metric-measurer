"""Read the official indicator list from the saved UN framework spreadsheet."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _sheet_rows(path: Path):
    """Yield each row of the first worksheet as a {column letter: text} mapping."""

    with zipfile.ZipFile(path) as archive:
        shared = [
            "".join(node.text or "" for node in item.iter(f"{_NS}t"))
            for item in ElementTree.fromstring(
                archive.read("xl/sharedStrings.xml")
            ).findall(f"{_NS}si")
        ]
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    for row in sheet.iter(f"{_NS}row"):
        cells = {}
        for cell in row.findall(f"{_NS}c"):
            value = cell.find(f"{_NS}v")
            if value is None:
                continue
            text = shared[int(value.text)] if cell.get("t") == "s" else value.text
            cells[re.sub(r"\d", "", cell.get("r"))] = " ".join(text.split())
        yield cells


def read_framework(path: Path) -> list[dict[str, str]]:
    """Return one record per listed indicator, in framework order."""

    records, goal, target, first_listing = [], "", "", {}
    for cells in _sheet_rows(path):
        heading = cells.get("B", "")
        if match := re.match(r"Goal (\d+)\.", heading):
            goal = match.group(1)
        elif match := re.match(r"(\d+\.[0-9a-z]+)\s", heading):
            target = match.group(1)
        match = re.match(r"(\d+\.[0-9a-z]+\.\d+)\s+(.*)", cells.get("C", ""))
        if not match:
            continue
        indicator_id, name = match.groups()
        code = cells.get("D", "").strip()
        records.append(
            {
                "indicator_id": indicator_id,
                "goal": goal,
                "target": target,
                "name": name,
                "unsd_code": code,
                "same_as": first_listing.get(code, "") if code else "",
            }
        )
        first_listing.setdefault(code, indicator_id)
    return records
