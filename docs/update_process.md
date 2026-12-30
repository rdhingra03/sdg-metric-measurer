# Updating the data

Updates happen only when a person asks for one. Nothing is scheduled.

```
python scripts/update_data.py
```

`--offline` rebuilds `open_sdg/` from the files already saved.
Keys are read from environment variables: `CENSUS_API_KEY` and `BLS_API_KEY`
(optional), `GSA_API_KEY` (an api.data.gov key, for FBI data) and
`NASS_API_KEY`. Without the last two, those sources keep their saved copies.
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

## Known limits

- EIA rejects requests from the command line (HTTP 403, before the key is read).
- FBI figures cover only agencies that reported, and exclude the current year.
- `BEA_API_KEY` is not used yet.
- The GitHub workflow `refresh-and-deploy.yml` is manual and covers only the
  original pipelines and data cards, not this full update.
- `open_sdg/` follows the Open SDG layout but has not been checked or built with
  `sdg-build`. To do so: `pip install -r open_sdg/requirements.txt`, then in
  `open_sdg/` run `python scripts/check_data.py` and `python scripts/build_data.py`.

After changing `method_review.json` or the connectors, rebuild the catalog with
`python scripts/build_source_catalog.py`.
