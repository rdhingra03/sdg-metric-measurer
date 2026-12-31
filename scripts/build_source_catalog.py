#!/usr/bin/env python3
"""Write metadata/source_catalog.csv: the documented U.S. source and method per indicator.

Method text is copied from the U.S. metadata in baseline/. The dataset, collection
type and notes come from metadata/method_review.json, written by reading that text.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdg_pipeline.metadata import load_us_metadata, us_method, us_source, us_urls  # noqa: E402

PIPELINES = "3.1.2 3.4.2 3.6.1 3.7.2 3.9.3 4.2.2 8.5.2 8.6.1 8.a.1 10.b.1 15.a.1 15.b.1 17.2.1".split()


def main() -> None:
    read = lambda name: (ROOT / "metadata" / name).read_text(encoding="utf-8")
    review = json.loads(read("method_review.json"))
    connectors = json.loads(read("connectors.json"))
    # Extra series count as connected sources; connectors take precedence.
    connectors = json.loads(read("series_sources.json")) + connectors
    framework = list(csv.DictReader(read("indicator_registry.csv").splitlines()))
    rows = []
    for record in framework:
        indicator = record["indicator_id"]
        meta = load_us_metadata(ROOT / "baseline" / "sdg-data-usa", indicator)
        note = review.get(indicator, {})
        source = us_source(meta)
        connected = {c["role"]: c["label"] for c in connectors if c["indicator"] == indicator}
        if indicator in PIPELINES:
            connected["primary"] = "Project pipeline (docs/pipelines)"
        rows.append(
            {
                "indicator_id": indicator,
                "name": record["name"],
                "documentation": "U.S. source documented" if source or note.get("dataset")
                else "no U.S. source documented" if meta else "no U.S. metadata",
                "us_source": source,
                "dataset": note.get("dataset", ""),
                "collection": note.get("collection", ""),
                "us_method": us_method(meta) if source else "",
                "unit": " ".join(str(meta.get("UNIT_MEASURE") or "").split()),
                "periodicity": " ".join(str(meta.get("periodicity") or "").split()),
                "documented_urls": " | ".join(us_urls(meta)),
                "primary_connector": connected.get("primary", ""),
                "alternative_connector": connected.get("alternative", ""),
                "review_note": note.get("note", ""),
            }
        )
    with (ROOT / "metadata" / "source_catalog.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    documented = [r for r in rows if r["documentation"] == "U.S. source documented"]
    print(f"{len(rows)} indicators; U.S. source documented for {len(documented)}")
    print("  with a connector:", sum(bool(r["primary_connector"] or r["alternative_connector"]) for r in documented))


if __name__ == "__main__":
    main()
