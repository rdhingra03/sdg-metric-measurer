"""Read the U.S. indicator metadata kept in the Open SDG baseline."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

EMPTY = {"", "under review", "continue research on source data", "n/a", "na", "tbd", "none"}


def _read(path: Path) -> dict:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".md":
        match = re.match(r"\s*---\s*\n(.*?)\n---", text, re.S)
        text = match.group(1) if match else ""
    return yaml.safe_load(text) or {}


def load_us_metadata(baseline: Path, indicator_id: str) -> dict:
    """Merge the .md and .yml metadata files of one indicator."""

    merged: dict = {}
    stem = indicator_id.replace(".", "-")
    for suffix in (".md", ".yml"):
        path = baseline / "meta" / f"{stem}{suffix}"
        if path.exists():
            merged.update({k: v for k, v in _read(path).items() if v not in (None, "")})
    return merged


def _clean(value) -> str:
    text = " ".join(str(value or "").split())
    return "" if text.rstrip(".").lower() in EMPTY else text


def us_source(meta: dict) -> str:
    """Return the U.S. organisation or publication the metadata names, if any."""

    for key in ("source_organisation_1", "CONTACT_ORGANISATION", "SOURCE_TYPE", "DATA_SOURCE"):
        if text := _clean(meta.get(key)):
            return text
    return ""


def us_method(meta: dict) -> str:
    for key in ("us_method_of_computation", "DATA_COMP", "method_of_computation",
                "actual_indicator_available_description"):
        if text := _clean(meta.get(key)):
            return text
    return ""


def us_urls(meta: dict) -> list[str]:
    urls: list[str] = []
    for key in ("source_url_1", "source_url_2", "SOURCE_TYPE", "source_notes_1", "source_notes_2",
                "international_and_national_references"):
        for url in re.findall(r"https?://[^\s'\"<>\])]+", str(meta.get(key) or "")):
            url = url.rstrip(".,;")
            if "unstats.un.org" not in url and url not in urls:
                urls.append(url)
    return urls
