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

from sdg_pipeline import connectors, series, tables  # noqa: E402


def main() -> None:
    specs = json.loads((ROOT / "metadata" / "connectors.json").read_text(encoding="utf-8"))
    target = ROOT / "source_data"
    bea = {c for s in specs if s["kind"] == "bea" for c in s["codes"]}
    bea |= {c for s in specs for c in s.get("bea_codes", [])}
    extra = json.loads((ROOT / "metadata" / "series_sources.json").read_text(encoding="utf-8"))
    if any(s["kind"] in ("nipa_per_capita", "nndss_malaria") for s in extra):
        bea |= {"B230RC"} | {s["code"] for s in extra if s["kind"] == "nipa_per_capita"}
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
    def codes(kind):
        return [s["codes"] for s in specs if s["kind"] == kind]

    for table in sorted({c[0] for c in codes("census_poverty")}):
        jobs[f"census_poverty:{table}"] = lambda t=table: tables.fetch_census_poverty(t, target)
    for subject, grade in sorted({(c[0], c[1]) for c in codes("naep")}):
        jobs[f"naep:{subject}:{grade}"] = lambda s=subject, g=grade: tables.fetch_naep(s, g, target)
    for kind, fetch in (("bea_ita", tables.fetch_bea_ita), ("bea_industry", tables.fetch_bea_industry)):
        if wanted := sorted({c for group in codes(kind) for c in group}):
            jobs[kind] = lambda f=fetch, w=wanted: f(w, target)
    if codes("msti"):
        jobs["msti"] = lambda: tables.fetch_msti(target)
    if codes("acs"):
        jobs["acs"] = lambda: tables.fetch_acs(target)
    for spec in json.loads((ROOT / "metadata" / "series_sources.json").read_text(encoding="utf-8")):
        shared = ("ers_farm", "oecd_material", "oecd_aid", "nipa_per_capita",
                  "census_spm", "nass_producers", "ncvs", "yrbs_aces",
                  "foodsec", "unbanked", "spm_micro", "broadband", "bank_offices")
        name = spec["kind"] if spec["kind"] in shared else f"{spec['kind']}:{spec['code']}"
        jobs.setdefault(name, lambda s=spec: series.fetch(s, target))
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
