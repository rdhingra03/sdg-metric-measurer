#!/usr/bin/env python3
"""Update every indicator. Run this when a person decides to check for new data.

Downloads come first and are saved; all calculation then reads the saved files.
A source that cannot be reached keeps its last saved copy, and indicators
without a usable new source keep the archived data.
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STEPS = (
    ("U.S. federal pipelines", ["scripts/refresh_all.py"]),
    ("Connected sources", ["scripts/fetch_sources.py"]),
    ("UN reference data", ["scripts/fetch_unsd_all.py"]),
    ("Open SDG files", ["scripts/build_open_sdg.py"]),
    ("Source catalog", ["scripts/build_source_catalog.py"]),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--offline", action="store_true", help="rebuild from saved files without downloading"
    )
    offline = parser.parse_args().offline
    failed = []
    for name, command in STEPS[-2:] if offline else STEPS:
        print(f"== {name}", flush=True)
        if subprocess.run([sys.executable, *command], cwd=ROOT).returncode:
            failed.append(name)
    print(
        "Review metadata/update_status.csv and source_data/fetch_status.json, "
        "then commit the changes you accept."
    )
    if failed:
        raise SystemExit(f"Steps that failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
