"""Read a web API or page through a headless browser.

EIA's API refused this project's key from ordinary HTTP clients but answered it
from headless Edge, so the request goes through an installed browser. One CDC
report page is read the same way.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile

NAMES = ("msedge", "google-chrome", "chrome", "chromium", "chromium-browser")
WINDOWS_PATHS = (
    r"Microsoft\Edge\Application\msedge.exe",
    r"Google\Chrome\Application\chrome.exe",
)


def find_browser() -> str:
    """Return the browser to use. SDG_BROWSER overrides the search."""

    if chosen := os.environ.get("SDG_BROWSER"):
        return chosen
    for name in NAMES:
        if found := shutil.which(name):
            return found
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        for path in WINDOWS_PATHS:
            candidate = os.path.join(os.environ.get(root, ""), path)
            if os.environ.get(root) and os.path.exists(candidate):
                return candidate
    raise ValueError("no Edge or Chrome browser found; set SDG_BROWSER")


def parse_page(page: str) -> dict:
    """Extract the JSON object from the browser's rendering of a JSON reply."""

    text = html.unescape(re.sub(r"<[^<>]*>", "", page))
    if "{" not in text:
        raise ValueError("the browser did not receive JSON")
    return json.JSONDecoder().raw_decode(text[text.index("{") :])[0]


def get_json(url: str, timeout: int = 120) -> dict:
    """Load a JSON reply in the browser."""

    return parse_page(get_page(url, timeout))


def get_page(url: str, timeout: int = 120) -> str:
    """Load ``url`` in a throwaway headless profile and return the document.

    The URL can hold an API key, so errors raised here never repeat it.
    """

    browser = find_browser()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        command = [
            browser,
            "--headless=new",
            "--disable-gpu",
            f"--user-data-dir={profile}",
            "--dump-dom",
            url,
        ]
        try:
            run = subprocess.run(command, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError("the browser request timed out") from None
        except OSError:
            raise ValueError("the browser could not be started") from None
    return run.stdout.decode("utf-8", "replace")
