# Updating the data

Updates happen only when a person asks for one. Nothing is scheduled.

```
python scripts/update_data.py
```

`--offline` rebuilds `open_sdg/` from the files already saved.
Keys are read from environment variables: `CENSUS_API_KEY` and `BLS_API_KEY`
(optional), `GSA_API_KEY` (an api.data.gov key, for FBI data) and
`NASS_API_KEY`, plus `EIA_API_KEY` for EIA. Without the last two, those sources keep their saved copies.
Afterwards, review the changes and commit the ones you accept.

## Which source is listed first

Each source is a separate series; sources are never spliced together.

1. **Primary:** a U.S. federal source.
2. **Alternative:** a documented substitute (currently the World Bank API).
3. **Historic:** the data archived from sdg.data.gov.
4. **UN reference:** used first only where none of the above exists. It is not a
   U.S. source and does not count as an update of U.S. reporting.

A primary or alternative source moves ahead of the historic data only if it is
at least as recent and reproduces it: at least three overlapping years, 80% of
them within 2% (or within the rounding of the archived figure). Otherwise it is
shown alongside and the indicator is marked `needs_review`. The original
project pipelines are exempt from this test; see `docs/pipelines/`.

If a download fails, the last saved copy is used and the failure is recorded in
`source_data/fetch_status.json`.

## Where things are recorded

| File | Content |
|---|---|
| `metadata/source_catalog.csv` | documented U.S. source, dataset, method and connectors of every indicator |
| `metadata/method_review.json` | dataset, collection type and notes, written from the U.S. metadata |
| `metadata/connectors.json` | sources that are downloaded automatically |
| `metadata/update_status.csv` | which source each indicator uses, and why |
| `metadata/link_check.csv` | whether recorded source addresses answer (`python scripts/check_links.py`) |

In the catalog, "identified, not connected" names a likely substitute that has
not been downloaded or checked.

## Extra series

`metadata/series_sources.json` lists ILO, WHO, World Bank and BTS series added
beside the original data. An alternative series is listed first only where there
is no original data, unless its entry says `"lead": true`: then a newer series
opens the page, labelled a stand-in, and the original stays in the series menu.
They are not compared with it, and some measure something
related, not the same thing. `metadata/data_gaps.csv`, rebuilt on each run,
lists indicators with no data or none newer than three years ago.

Series for formerly empty indicators are in `src/sdg_pipeline/federal.py`
(USDA, CDC, Census, BEA, BJS and OECD).
BJS's crime survey is downloaded a year at a time and only weighted totals are
kept; that step takes several minutes. The youth abuse figures are computed from the
Youth Risk Behavior Survey's raw files; new odd years are found automatically,
provided CDC keeps the file names and question titles.
Survey figures computed from raw records (food security, unbanked households,
Supplemental Poverty Measure, crime) are in `surveys.py` and `federal.py`. NASA
SEDAC's files need `EARTHDATA_TOKEN` (a free Earthdata account; tokens expire),
sent only to `earthdata.nasa.gov` hosts. `ERS_API_KEY` is used for USDA.
Every request identifies the project and its purpose (`identity.py`); set
`SDG_CONTACT` to add a contact address.

`metadata/gap_research.json` records what was checked for the indicators still
empty. It is written by hand and does not update itself.

## Known limits

- EIA refused this project's key from Python and PowerShell (HTTP 403) but
  answered it from a headless browser, so EIA is read through an installed
  Chrome or Chromium (`SDG_BROWSER` overrides the choice). The cause of the refusal is not
  known. The key is briefly visible in the local process list during a request.
- FBI figures cover only agencies that reported, and exclude the current year.
- `BEA_API_KEY` is needed for the international-transactions and GDP-by-industry
  series; other BEA figures come from its open NIPA file. `CENSUS_API_KEY` is
  needed for the ACS managers series.
- New NAEP results are picked up automatically: each update asks for every year
  after the last listed one, up to the current year.
- The GitHub workflow `refresh-and-deploy.yml` is manual and covers only the
  original pipelines and data cards, not this full update.
- `open_sdg/` passed `sdg-build` 2.3.1's check and build on 31 December 2026
  under Python 3.13. `sdg-build` requires pandas 1.x, which has no build for
  3.13, so it ran with pandas 2 and two removed pandas functions restored in the
  scratch environment. To repeat it on a Python that supports pandas 1.x:
  `pip install -r open_sdg/requirements.txt`, then in `open_sdg/` run
  `python scripts/check_data.py` and `python scripts/build_data.py`.

After changing `method_review.json` or the connectors, rebuild the catalog with
`python scripts/build_source_catalog.py`.
