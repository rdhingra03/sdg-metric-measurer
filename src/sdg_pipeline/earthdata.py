"""NASA SEDAC's SDG datasets, read from Earthdata with the user's token.

``fetch`` downloads a dataset's CSV archive and keeps only the U.S. rows;
``rows`` turns those into national figures. Needs EARTHDATA_TOKEN.
"""

from __future__ import annotations

import csv
import io
import os
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .identity import USER_AGENT
from .snapshot import save_snapshot

DATA_URL = (
    "https://data.earthdata.nasa.gov/nasa-earth/human-dimensions/sedac-root/"
    "downloads/data/sdgi/{0}/{0}-csv.zip"
)
RELEASE_YEAR = 2023
# Series code: dataset, member ending, numerator and denominator (or one percentage).
DATASETS = {
    "electricity": ("sdgi-7-1-1-access-electricity-2023", "-national.csv", "SDG711pct", None),
    "rural_roads": ("sdgi-9-1-1-rai-2023", "-national.csv", "SDG911pct", None),
    "transit": ("sdgi-11-2-1-urban-access-public-transport-2023", "-table.csv",
                "Access_POP", "Total_POP"),
    "public_space": ("sdgi-11-7-1-urban-public-space-availability-access-2023", "-table.csv",
                     "AREA_PS", "AREA"),
    "public_space_access": ("sdgi-11-7-1-urban-public-space-availability-access-2023",
                            "-table.csv", "Access_POP", "Total_POP"),
}
PAGES = {"sedac": "https://search.earthdata.nasa.gov/search?q=CIESIN%20ESDIS%20SDG"}


class TokenStaysWithNasa(urllib.request.HTTPRedirectHandler):
    """Drop the token when a download is redirected outside NASA's hosts."""

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        new = super().redirect_request(request, fp, code, msg, headers, newurl)
        host = urllib.parse.urlsplit(newurl).hostname or ""
        if new and not host.endswith(".earthdata.nasa.gov"):
            new.remove_header("Authorization")
        return new


def path_for(spec: dict, root: Path) -> Path:
    return root / "nasa" / f"{DATASETS[spec['code']][0]}-usa.csv"


def _download(url: str, attempts: int = 3) -> bytes:
    token = os.environ.get("EARTHDATA_TOKEN", "").strip()
    if not token:
        raise ValueError("EARTHDATA_TOKEN is not set")
    opener = urllib.request.build_opener(TokenStaysWithNasa)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Authorization": f"Bearer {token}"}
    )
    for attempt in range(1, attempts + 1):
        try:
            with opener.open(request, timeout=120) as response:
                return response.read()
        except OSError:
            if attempt == attempts:
                raise
            time.sleep(5 * attempt)
    raise ValueError("attempts must be at least 1")


def us_rows(table: str) -> str:
    """The header and U.S. rows of a SEDAC table, as CSV."""

    reader = csv.DictReader(io.StringIO(table))
    country = "ISO3" if "ISO3" in reader.fieldnames else "CTR_MN_ISO"
    output = io.StringIO()
    writer = csv.DictWriter(output, reader.fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(r for r in reader if r[country] == "USA")
    return output.getvalue()


def fetch(spec: dict, root: Path) -> None:
    name, ending = DATASETS[spec["code"]][:2]
    url = DATA_URL.format(name)
    with zipfile.ZipFile(io.BytesIO(_download(url))) as archive:
        member = next(n for n in archive.namelist() if n.endswith(ending))
        table = us_rows(archive.read(member).decode("utf-8-sig"))
    if table.count("\n") < 2:
        raise ValueError(f"{name} has no U.S. rows")
    path = path_for(spec, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path.parent, path.name, table.encode("utf-8"), url)


def rows(spec: dict, root: Path) -> list[dict]:
    _, _, numerator, denominator = DATASETS[spec["code"]]
    records = csv.DictReader(io.StringIO(path_for(spec, root).read_text(encoding="utf-8")))
    top = bottom = 0.0
    for record in records:
        value = float(record[numerator])
        whole = float(record[denominator]) if denominator else 1.0
        if value < 0 or whole < 0:  # -9999 marks missing values
            continue
        top += value
        bottom += whole
    if not bottom:
        return []
    value = round((100 if denominator else 1) * top / bottom, 1)
    return [{"year": RELEASE_YEAR, "value": str(value), "dimensions": {}}]
