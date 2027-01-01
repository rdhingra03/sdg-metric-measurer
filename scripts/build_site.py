#!/usr/bin/env python3
"""Build the local preview: the Open SDG data build, then the Jekyll site."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "open_sdg"
SITE = ROOT / "site"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--serve", action="store_true", help="serve the site after building")
    parser.add_argument("--port", default="4000")
    args = parser.parse_args()

    python = os.environ.get("SDG_BUILD_PYTHON", sys.executable)
    environment = os.environ | {"PYTHONUTF8": "1"}
    shutil.rmtree(DATA / "_build", ignore_errors=True)
    subprocess.run([python, "scripts/build_data.py"], cwd=DATA, env=environment, check=True)
    shutil.rmtree(SITE / "data-build", ignore_errors=True)
    # OneDrive can hold a folder open, so copy over whatever could not be removed.
    shutil.copytree(DATA / "_build", SITE / "data-build", dirs_exist_ok=True)

    bundle = shutil.which("bundle")
    if not bundle:
        raise SystemExit("Ruby's bundle command was not found")
    action = ["serve", "--host", "127.0.0.1", "--port", args.port] if args.serve else ["build"]
    subprocess.run([bundle, "exec", "jekyll", *action], cwd=SITE, env=environment, check=True)


if __name__ == "__main__":
    main()
