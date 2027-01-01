#!/usr/bin/env python3
"""Refresh every automated source while preserving last-known-good outputs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STANDARDIZED_DIR = PROJECT_ROOT / "data_processed" / "standardized"
COMPARISON_DIR = PROJECT_ROOT / "data_processed" / "comparison"
STATUS_PATH = PROJECT_ROOT / "output" / "data_cards" / "refresh-status.json"


@dataclass(frozen=True)
class Pipeline:
    """One existing refresh command and the last-known-good files it owns."""

    name: str
    command: tuple[str, ...]
    outputs: tuple[Path, ...]


def standardized_paths(*indicator_ids: str) -> tuple[Path, ...]:
    return tuple(
        STANDARDIZED_DIR / f"sdg_{indicator_id.replace('.', '_')}.csv"
        for indicator_id in indicator_ids
    )


US_PIPELINES = (
    Pipeline(
        "CDC WONDER natality (3.1.2, 3.7.2)",
        ("scripts/fetch_nvss_natality_batch.py",),
        standardized_paths("3.1.2", "3.7.2"),
    ),
    Pipeline(
        "CDC WONDER mortality (3.4.2, 3.6.1, 3.9.3)",
        ("scripts/fetch_nvss_mortality_batch.py",),
        standardized_paths("3.4.2", "3.6.1", "3.9.3"),
    ),
    Pipeline(
        "Census CPS school readiness (4.2.2)",
        ("scripts/fetch_sdg_4_2_2.py",),
        standardized_paths("4.2.2"),
    ),
    Pipeline(
        "BLS unemployment (8.5.2)",
        ("scripts/fetch_sdg_8_5_2.py",),
        standardized_paths("8.5.2"),
    ),
    Pipeline(
        "BLS youth education and employment (8.6.1)",
        ("scripts/fetch_sdg_8_6_1.py",),
        standardized_paths("8.6.1"),
    ),
    Pipeline(
        "OECD donor finance (8.a.1, 10.b.1, 17.2.1)",
        ("scripts/fetch_oecd_donor_finance_batch.py",),
        standardized_paths("8.a.1", "10.b.1", "17.2.1"),
    ),
    Pipeline(
        "OECD biodiversity ODA (15.a.1, 15.b.1)",
        ("scripts/fetch_sdg_15_a_1_15_b_1.py",),
        standardized_paths("15.a.1", "15.b.1"),
    ),
)

UNSD_PIPELINE = Pipeline(
    "UNSD comparisons",
    ("scripts/fetch_unsd_comparisons.py",),
    tuple(
        COMPARISON_DIR / f"sdg_{indicator_id.replace('.', '_')}.csv"
        for indicator_id in (
            "3.1.2", "3.4.2", "3.6.1", "3.7.2", "3.9.3", "4.2.2",
            "8.5.2", "8.6.1", "8.a.1", "10.b.1", "15.a.1", "15.b.1",
            "17.2.1",
        )
    ),
)

CARD_PIPELINE = Pipeline(
    "Data-card build",
    ("scripts/build_data_cards.py",),
    (PROJECT_ROOT / "output" / "data_cards" / "index.html",),
)

PIPELINES = (*US_PIPELINES, UNSD_PIPELINE, CARD_PIPELINE)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_previous_status(path: Path = STATUS_PATH) -> dict[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def snapshot_outputs(paths: Sequence[Path]) -> dict[Path, bytes | None]:
    return {path: path.read_bytes() if path.exists() else None for path in paths}


def _write_bytes_atomically(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def restore_outputs(snapshot: dict[Path, bytes | None]) -> None:
    """Restore baselines if a subprocess exits after a partial write."""

    for path, content in snapshot.items():
        if content is None:
            if path.exists():
                path.unlink()
        else:
            _write_bytes_atomically(path, content)


def concise_error(completed: subprocess.CompletedProcess[str]) -> str:
    lines = [line.strip() for line in (completed.stderr or "").splitlines() if line.strip()]
    message = lines[-1] if lines else f"command exited with status {completed.returncode}"
    return message[:240]


def default_runner(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *command],
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def run_pipeline(
    pipeline: Pipeline,
    previous: dict[str, object],
    *,
    runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] = default_runner,
    clock: Callable[[], datetime] = utc_now,
) -> dict[str, object]:
    started = clock()
    snapshot = snapshot_outputs(pipeline.outputs)
    try:
        completed = runner(pipeline.command)
    except Exception as error:  # subprocess launch failures should not stop siblings
        completed = subprocess.CompletedProcess(pipeline.command, 1, "", str(error))
    finished = clock()

    succeeded = completed.returncode == 0
    if not succeeded:
        restore_outputs(snapshot)
    if completed.stdout:
        print(completed.stdout, end="")
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr)

    result: dict[str, object] = {
        "name": pipeline.name,
        "started_at": timestamp(started),
        "completed_at": timestamp(finished),
        "status": "success" if succeeded else "failure",
        "latest_successful_refresh": (
            timestamp(finished) if succeeded else previous.get("latest_successful_refresh")
        ),
    }
    if not succeeded:
        result["error"] = concise_error(completed)
    return result


def write_status(status: dict[str, object], path: Path = STATUS_PATH) -> None:
    content = (json.dumps(status, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _write_bytes_atomically(path, content)


def refresh_all(
    *,
    runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] = default_runner,
    clock: Callable[[], datetime] = utc_now,
    status_path: Path = STATUS_PATH,
) -> dict[str, object]:
    started = clock()
    previous = read_previous_status(status_path)
    previous_by_name = {
        item.get("name"): item
        for item in previous.get("pipelines", [])
        if isinstance(item, dict)
    }
    results = []

    for pipeline in (*US_PIPELINES, UNSD_PIPELINE):
        result = run_pipeline(
            pipeline, previous_by_name.get(pipeline.name, {}), runner=runner, clock=clock
        )
        results.append(result)
        print(f"[{result['status']}] {pipeline.name}")

    # Publish status before the card build so its timestamp can appear in the header.
    provisional = {
        "overall_refresh_timestamp": timestamp(started),
        "overall_status": (
            "success" if all(item["status"] == "success" for item in results) else "partial_failure"
        ),
        "pipelines": results,
    }
    write_status(provisional, status_path)

    card_result = run_pipeline(
        CARD_PIPELINE,
        previous_by_name.get(CARD_PIPELINE.name, {}),
        runner=runner,
        clock=clock,
    )
    results.append(card_result)
    status = {
        "overall_refresh_timestamp": timestamp(started),
        "overall_status": (
            "success" if all(item["status"] == "success" for item in results) else "partial_failure"
        ),
        "pipelines": results,
    }
    write_status(status, status_path)
    print(f"[{card_result['status']}] {CARD_PIPELINE.name}")
    return status


def check_status(path: Path = STATUS_PATH) -> int:
    """Return 1, naming each failed source, unless the last refresh fully worked.

    The workflow runs this after deploying, so last-known-good data stays online
    while the run itself is reported as failed.
    """

    status = read_previous_status(path)
    if status.get("overall_status") == "success":
        print("All sources refreshed successfully.")
        return 0
    failures = [
        item
        for item in status.get("pipelines", [])
        if isinstance(item, dict) and item.get("status") != "success"
    ]
    if not failures:
        print("::error::No successful refresh status was found.")
    for item in failures:
        print(f"::error::{item.get('name')}: {item.get('error', 'failed')}")
    return 1


def main(arguments: Sequence[str] = ()) -> int:
    if "--check" in arguments:
        return check_status()
    status = refresh_all()
    # Source failures are intentionally non-fatal when last-known-good data lets
    # the site build. A card-build failure must stop deployment.
    return 0 if status["pipelines"][-1]["status"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
