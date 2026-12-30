#!/usr/bin/env python3
"""Download every United States record in the UN SDG database (no analysis).

One gzipped file per indicator holds the API's pages exactly as returned, so
later steps can be rerun and audited without network access.
"""

import json
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdg_pipeline.registry import read_framework  # noqa: E402
from sdg_pipeline.snapshot import download, save_snapshot  # noqa: E402

ENDPOINT = "https://unstats.un.org/SDGAPI/v1/sdg/Indicator/Data"
UNITED_STATES = "840"
PAGE_SIZE = 1000


def indicator_url(indicator_id: str, page: int) -> str:
    query = {
        "indicator": indicator_id,
        "areaCode": UNITED_STATES,
        "pageSize": PAGE_SIZE,
        "page": page,
    }
    return f"{ENDPOINT}?{urllib.parse.urlencode(query)}"


def fetch_indicator(indicator_id: str) -> tuple[str, bytes]:
    """Return a JSON array of the raw page responses for one indicator."""

    pages = [download(indicator_url(indicator_id, 1))]
    total = json.loads(pages[0])["totalPages"]
    for page in range(2, total + 1):
        pages.append(download(indicator_url(indicator_id, page)))
    return indicator_id, b"[" + b",".join(pages) + b"]"


def main() -> None:
    framework = read_framework(ROOT / "source_data" / "un_framework" / "framework.xlsx")
    identifiers = [record["indicator_id"] for record in framework]
    # Download everything before writing, so a failure leaves the old set intact.
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(fetch_indicator, identifiers))
    directory = ROOT / "source_data" / "unsd"
    changed = sum(
        save_snapshot(
            directory,
            f"{indicator_id}.json.gz",
            content,
            indicator_url(indicator_id, 1),
        )
        for indicator_id, content in results
    )
    print(f"Fetched {len(results)} indicators; {changed} changed.")


if __name__ == "__main__":
    main()
