# sdg-metric-measurer
Automated pipeline for sourcing, organizing, and reporting U.S. SDG metrics using public datasets.

 SDG Metric Measurer

This repository supports a project to identify, source, organize, and report United Nations Sustainable Development Goal metrics using public datasets.

## Project Goals

- Identify public datasets aligned with SDG goals, targets, and indicators
- Build a structured data inventory for SDG-related datasets
- Create an automated pipeline for processing and reporting metrics
- Generate SDG-branded data cards showing metric values, sources, and notes

## Automated refresh

`python3 scripts/refresh_all.py` runs the seven existing U.S. source-family
pipelines, refreshes the reviewed UNSD comparison layer, and rebuilds the data
cards. A failure in one external source is recorded in
`output/data_cards/refresh-status.json`; its last-known-good standardized files
are restored and the remaining sources continue.

The weekly `refresh-and-deploy.yml` GitHub Actions workflow performs this refresh
in a fresh checkout and deploys `output/data_cards/` without committing generated
data. The pipelines require no third-party Python packages. Two repository
secrets are optional: `CENSUS_API_KEY` lets the SDG 4.2.2 pipeline prefer the
Census Microdata API, and `BLS_API_KEY` raises the BLS request limit. The public
fallbacks remain available when they are absent. The workflow run is marked
failed, after deployment, when any source did not refresh.

## All indicators in Open SDG format

`open_sdg/` holds data and metadata for the full UN indicator framework, and
`metadata/indicator_registry.csv` lists every indicator with the latest year
available from each source. Indicators without data have no data file.

Fetching and analysis are separate. The first two commands only download and
save source files under `source_data/`; the third reads saved files only.

```
python scripts/fetch_sdg_framework.py
python scripts/fetch_unsd_all.py
python scripts/build_open_sdg.py
```

Each value belongs to a series naming its source (U.S. federal pipeline, UN SDG
database, or the former sdg.data.gov). Series from different sources are not
spliced. These three commands are not yet part of the weekly workflow, and the
output has not yet been built with `sdg-build`.
