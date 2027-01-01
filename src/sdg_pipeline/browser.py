"""Read a web API or page through a headless browser.

EIA's API refused this project's key from ordinary HTTP clients but answered it
from a headless browser, so the request goes through installed Chrome.
"""

from __future__ import annotations

import glob
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache

from .identity import USER_AGENT

HEADLESS_NAMES = ("chrome-headless-shell", "chrome-headless-shell.exe")
NAMES = ("google-chrome", "chrome", "chromium", "chromium-browser")
WINDOWS_PATHS = (
    r"Google\Chrome\Application\chrome.exe",
)


def find_browser() -> str:
    """Return the Chrome to use. SDG_BROWSER overrides the search.

    Chrome's headless build is preferred where a browser-automation tool has
    downloaded it; the full test build hung here when run headless.
    """

    if chosen := os.environ.get("SDG_BROWSER"):
        return chosen
    cache = os.path.expanduser("~/.cache/puppeteer")
    shells = glob.glob(f"{cache}/chrome-headless-shell/*/*/chrome-headless-shell*")
    if programs := [p for p in shells if os.path.basename(p) in HEADLESS_NAMES]:
        return max(programs, key=_version)
    for name in NAMES:
        if found := shutil.which(name):
            return found
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        for path in WINDOWS_PATHS:
            candidate = os.path.join(os.environ.get(root, ""), path)
            if os.environ.get(root) and os.path.exists(candidate):
                return candidate
    # Chrome for Testing, as downloaded by browser-automation tools.
    cached = glob.glob(f"{cache}/chrome/*/chrome-*/chrome*")
    programs = [p for p in cached if os.path.basename(p) in ("chrome", "chrome.exe")]
    if programs:
        return max(programs, key=_version)
    raise ValueError("no Chrome or Chromium browser found; set SDG_BROWSER")


def _version(path: str) -> tuple:
    found = re.search(r"-(\d+(?:\.\d+)+)", path)
    return tuple(int(part) for part in found.group(1).split(".")) if found else ()


def _run(browser: str, arguments: list[str], url: str, timeout: int) -> str:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        command = [browser, "--headless=new", "--disable-gpu", f"--user-data-dir={profile}",
                   *arguments, "--dump-dom", url]
        try:
            run = subprocess.run(command, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError("the browser request timed out") from None
        except OSError:
            raise ValueError("the browser could not be started") from None
    return run.stdout.decode("utf-8", "replace")


@lru_cache(maxsize=1)
def identified_agent(browser: str) -> str:
    """The browser's own user agent followed by this project's identification."""

    page = _run(browser, [], "data:text/html,<script>document.write(navigator.userAgent)</script>", 60)
    own = re.search(r"<body>([^<]*Mozilla[^<]*)", page)
    return f"{html.unescape(own.group(1))} {USER_AGENT}" if own else USER_AGENT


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
    return _run(browser, [f"--user-agent={identified_agent(browser)}"], url, timeout)
