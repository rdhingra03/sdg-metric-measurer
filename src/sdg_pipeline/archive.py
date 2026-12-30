"""Read the public baseline CSV files kept in ``baseline/sdg-data-usa``."""

from __future__ import annotations

from pathlib import Path


class BaselineReadError(RuntimeError):
    """A requested baseline file could not be read."""


def read_baseline_csv(baseline_dir: Path, filename: str) -> str:
    """Return the text of one baseline CSV, without any byte-order mark."""

    path = baseline_dir / filename
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise BaselineReadError(f"Could not read baseline file {path}") from error
