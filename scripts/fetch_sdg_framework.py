#!/usr/bin/env python3
"""Download the official UN global indicator framework spreadsheet (no analysis)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdg_pipeline.snapshot import download, save_snapshot  # noqa: E402

URL = (
    "https://unstats.un.org/sdgs/indicators/"
    "Global-Indicator-Framework-after-2026-refinement-English.xlsx"
)


def main() -> None:
    content = download(URL)
    if not content.startswith(b"PK"):
        raise SystemExit("The framework download is not an xlsx file.")
    save_snapshot(ROOT / "source_data" / "un_framework", "framework.xlsx", content, URL)


if __name__ == "__main__":
    main()
