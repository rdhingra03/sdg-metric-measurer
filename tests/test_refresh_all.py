"""Offline tests for the all-source refresh orchestrator."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests.pipeline_test_utils import load_pipeline_module


refresh = load_pipeline_module("refresh_all_pipeline", "refresh_all.py")


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 8, 31, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        current = self.value
        self.value += timedelta(seconds=1)
        return current


class RefreshConfigurationTests(unittest.TestCase):
    def test_all_configured_pipeline_commands_and_indicator_ownership(self):
        self.assertEqual(
            [
                ("scripts/fetch_nvss_natality_batch.py",),
                ("scripts/fetch_nvss_mortality_batch.py",),
                ("scripts/fetch_sdg_4_2_2.py",),
                ("scripts/fetch_sdg_8_5_2.py",),
                ("scripts/fetch_sdg_8_6_1.py",),
                ("scripts/fetch_oecd_donor_finance_batch.py",),
                ("scripts/fetch_sdg_15_a_1_15_b_1.py",),
                ("scripts/fetch_unsd_comparisons.py",),
                ("scripts/build_data_cards.py",),
            ],
            [pipeline.command for pipeline in refresh.PIPELINES],
        )
        owned = [path.name for pipeline in refresh.US_PIPELINES for path in pipeline.outputs]
        self.assertEqual(13, len(owned))
        self.assertEqual(13, len(set(owned)))

    def test_configuration_is_deterministic(self):
        first = [(item.name, item.command, item.outputs) for item in refresh.PIPELINES]
        second = [(item.name, item.command, item.outputs) for item in refresh.PIPELINES]
        self.assertEqual(first, second)


class PipelineFailureTests(unittest.TestCase):
    def test_success_records_latest_successful_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output.csv"
            pipeline = refresh.Pipeline("source", ("source.py",), (output,))

            result = refresh.run_pipeline(
                pipeline,
                {},
                runner=lambda _command: subprocess.CompletedProcess([], 0, "ok\n", ""),
                clock=Clock(),
            )

        self.assertEqual("success", result["status"])
        self.assertEqual(result["completed_at"], result["latest_successful_refresh"])

    def test_failure_restores_existing_output_and_shortens_error(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output.csv"
            output.write_text("last known good\n", encoding="utf-8")
            pipeline = refresh.Pipeline("source", ("source.py",), (output,))

            def failing_runner(_command):
                output.write_text("partial bad data\n", encoding="utf-8")
                return subprocess.CompletedProcess([], 1, "", "details\ntemporary outage")

            result = refresh.run_pipeline(
                pipeline,
                {"latest_successful_refresh": "2026-08-24T12:00:00Z"},
                runner=failing_runner,
                clock=Clock(),
            )

            self.assertEqual("last known good\n", output.read_text(encoding="utf-8"))
        self.assertEqual("failure", result["status"])
        self.assertEqual("temporary outage", result["error"])
        self.assertEqual("2026-08-24T12:00:00Z", result["latest_successful_refresh"])

    def test_source_and_unsd_failures_do_not_prevent_card_build(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_output = root / "source.csv"
            unsd_output = root / "comparison.csv"
            card_output = root / "index.html"
            status_path = root / "refresh-status.json"
            source_output.write_text("old source", encoding="utf-8")
            unsd_output.write_text("old comparison", encoding="utf-8")

            sources = (
                refresh.Pipeline("source succeeds", ("success.py",), (source_output,)),
                refresh.Pipeline("source fails", ("failure.py",), (source_output,)),
            )
            unsd = refresh.Pipeline("UNSD comparisons", ("unsd.py",), (unsd_output,))
            cards = refresh.Pipeline("Data-card build", ("cards.py",), (card_output,))
            calls = []

            def runner(command):
                calls.append(tuple(command))
                if command[0] == "failure.py":
                    source_output.write_text("corrupt", encoding="utf-8")
                    return subprocess.CompletedProcess([], 1, "", "HTTP 503")
                if command[0] == "unsd.py":
                    unsd_output.write_text("corrupt", encoding="utf-8")
                    return subprocess.CompletedProcess([], 1, "", "rate limited")
                if command[0] == "cards.py":
                    card_output.write_text("built", encoding="utf-8")
                return subprocess.CompletedProcess([], 0, "", "")

            with (
                mock.patch.object(refresh, "US_PIPELINES", sources),
                mock.patch.object(refresh, "UNSD_PIPELINE", unsd),
                mock.patch.object(refresh, "CARD_PIPELINE", cards),
            ):
                status = refresh.refresh_all(
                    runner=runner, clock=Clock(), status_path=status_path
                )

            self.assertEqual(
                [("success.py",), ("failure.py",), ("unsd.py",), ("cards.py",)],
                calls,
            )
            self.assertEqual("old source", source_output.read_text(encoding="utf-8"))
            self.assertEqual("old comparison", unsd_output.read_text(encoding="utf-8"))
            self.assertEqual("built", card_output.read_text(encoding="utf-8"))
            self.assertEqual("partial_failure", status["overall_status"])
            self.assertEqual("success", status["pipelines"][-1]["status"])
            persisted = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(status, persisted)
            self.assertEqual("2026-08-31T12:00:00Z", persisted["overall_refresh_timestamp"])


class StatusCheckTests(unittest.TestCase):
    def check(self, status):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "refresh-status.json"
            if status is not None:
                path.write_text(json.dumps(status), encoding="utf-8")
            return refresh.check_status(path)

    def test_full_success_passes(self):
        self.assertEqual(0, self.check({"overall_status": "success"}))

    def test_partial_failure_or_missing_status_fails(self):
        failed = {
            "overall_status": "partial_failure",
            "pipelines": [{"name": "source", "status": "failure", "error": "503"}],
        }
        self.assertEqual(1, self.check(failed))
        self.assertEqual(1, self.check(None))


if __name__ == "__main__":
    unittest.main()
