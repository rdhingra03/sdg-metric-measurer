#!/usr/bin/env python3
"""Download every source in metadata/connectors.json (no analysis).

Each download is independent. A failure is recorded in
source_data/fetch_status.json and the earlier snapshot, if any, is kept.
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdg_pipeline import connectors  # noqa: E402


def main() -> None:
    specs = json.loads((ROOT / "metadata" / "connectors.json").read_text(encoding="utf-8"))
    target = ROOT / "source_data"
    bea = {c for s in specs if s["kind"] == "bea" for c in s["codes"]}
    bea |= {c for s in specs for c in s.get("bea_codes", [])}
    eia = sorted({c for s in specs if s["kind"] == "eia" for c in s["codes"]})
    bls = [s for s in specs if s["kind"] == "bls"]
    jobs = {
        "bea": lambda: connectors.fetch_bea(bea, target),
        "bls": lambda: connectors.fetch_bls(
            sorted({c for s in bls for c in s["codes"]}),
            min(s["start_year"] for s in bls),
            target,
        ),
        "eia": lambda: connectors.fetch_eia(eia, target),
    }
    for spec in specs:
        if spec["kind"] == "worldbank":
            code = spec["codes"][0]
            jobs[f"worldbank:{code}"] = lambda code=code: connectors.fetch_world_bank(code, target)
        elif spec["kind"] == "fbi":
            for path in spec["codes"]:
                jobs[f"fbi:{path}"] = lambda path=path: connectors.fetch_fbi(path, target)
        elif spec["kind"] == "nass":
            item = spec["codes"][0]
            jobs["nass"] = lambda item=item: connectors.fetch_nass(item, target)
    status = {}
    for name, job in jobs.items():
        try:
            job()
            status[name] = {"result": "ok"}
        except Exception as error:  # one source must not stop the others
            message = f"{type(error).__name__}: {error}"
            for variable, value in os.environ.items():
                if variable.endswith("_API_KEY") and value.strip():
                    message = message.replace(value.strip(), "***")
            status[name] = {"result": "failed", "error": message[:200]}
            print(f"FAILED {name}: {status[name]['error']}")
    (target / "fetch_status.json").write_text(
        json.dumps({"checked": date.today().isoformat(), "sources": status}, indent=1) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"{sum(v['result'] == 'ok' for v in status.values())} of {len(status)} sources fetched")


if __name__ == "__main__":
    main()
