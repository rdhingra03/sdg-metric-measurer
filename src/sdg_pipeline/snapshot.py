"""Save downloaded source files unchanged, with provenance, for later analysis."""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import time
import urllib.request
from datetime import date
from pathlib import Path

from .identity import USER_AGENT


def download(url: str, attempts: int = 3) -> bytes:
    """Return the bytes at ``url``, retrying transient failures."""

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except (OSError, http.client.HTTPException):  # including a cut-off reply
            if attempt == attempts:
                raise
            time.sleep(5 * attempt)
    raise ValueError("attempts must be at least 1")


def save_snapshot(directory: Path, name: str, content: bytes, url: str) -> bool:
    """Write ``content`` and record its URL, date and checksum in manifest.json.

    Unchanged content is left alone, so the recorded date is when this version
    was first retrieved. Names ending in ``.gz`` are compressed reproducibly.
    URLs passed here must not contain credentials.
    """

    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / "manifest.json"
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest_path.exists()
        else {}
    )
    digest = hashlib.sha256(content).hexdigest()
    path = directory / name
    if path.exists() and manifest.get(name, {}).get("sha256") == digest:
        return False
    path.write_bytes(
        gzip.compress(content, mtime=0) if name.endswith(".gz") else content
    )
    manifest[name] = {"url": url, "retrieved": date.today().isoformat(), "sha256": digest}
    manifest_path.write_text(
        json.dumps(manifest, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return True
