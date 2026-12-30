#!/usr/bin/env python3
"""Check that each recorded primary source address still answers."""

import csv
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdg_pipeline.snapshot import USER_AGENT  # noqa: E402


def check(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            response.read(512)
            return "answers"
    except urllib.error.HTTPError as error:
        return "refused" if error.code in (401, 403, 429) else f"error {error.code}"
    except (OSError, ValueError):
        return "unreachable"


def main() -> None:
    with (ROOT / "metadata" / "source_catalog.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    urls = sorted({u for r in rows for u in r["primary_url"].split(" | ") if u})
    with ThreadPoolExecutor(8) as pool:
        results = dict(zip(urls, pool.map(check, urls)))
    with (ROOT / "metadata" / "link_check.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["url", "result", "checked"])
        writer.writerows([u, results[u], date.today().isoformat()] for u in urls)
    print({k: list(results.values()).count(k) for k in sorted(set(results.values()))})


if __name__ == "__main__":
    main()
