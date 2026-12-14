"""Synthetic-only end-to-end process and receipt validation; no agent/provider calls."""

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import psutil
import process_measurement
from process_measurement import assemble_worker_receipt, run_measured_worker


class MeasurementPipelineTests(unittest.TestCase):
    def test_missing_and_partial_timeout_usage_stay_unknown_or_partial_not_zero(self):
        measurement = {"timed_out": True, "measurement_complete": False}
        unknown = assemble_worker_receipt(
            measurement, {"usage_receipt": {}, "provider_usage_observation": {}}
        )
        partial = assemble_worker_receipt(
            measurement,
            {"usage_receipt": {"usage_available": False, "input_tokens": 123,
                               "total_tokens": None},
             "provider_usage_observation": {}},
        )

        self.assertEqual(unknown["usage_status"], "unknown_timeout")
        self.assertEqual(partial["usage_status"], "partial")
        self.assertEqual(partial["worker"]["usage_receipt"]["input_tokens"], 123)
        self.assertIsNone(partial["worker"]["usage_receipt"]["total_tokens"])

    def test_question_deadline_is_independent_of_a_blocked_memory_sample(self):
        with tempfile.TemporaryDirectory(prefix="hermes-measurement-timeout-") as tmp:
            root = Path(tmp)
            files = {name: root / name for name in ("ready", "continue", "done", "finish", "measurement")}
            release_sampler = __import__("threading").Event()
            original_sample = process_measurement.sample_working_set

            def blocked_sample(*_args, **_kwargs):
                release_sampler.wait(5)
                return original_sample(*_args, **_kwargs)

            process_measurement.sample_working_set = blocked_sample
            try:
                started = time.monotonic()
                measurement = run_measured_worker(
                    [sys.executable, "-c", "import time; time.sleep(30)"], cwd=root, env=None,
                    ready_file=files["ready"], continue_file=files["continue"],
                    done_file=files["done"], finish_file=files["finish"],
                    sample_interval_ms=10, measurement_file=files["measurement"], timeout_seconds=0.25,
                )
                elapsed = time.monotonic() - started
            finally:
                release_sampler.set()
                process_measurement.sample_working_set = original_sample

        self.assertTrue(measurement["timed_out"])
        self.assertEqual(measurement["usage_status"], "unknown_timeout")
        self.assertTrue(measurement["sampling_in_progress_at_timeout"])
        self.assertGreater(measurement["sampling_call_elapsed_ms_at_timeout"], 0)
        self.assertLess(elapsed, 2.0)
        self.assertIsNotNone(measurement["worker_exit_code"])

    def test_question_timeout_terminates_only_worker_tree_and_keeps_partial_measurement(self):
        with tempfile.TemporaryDirectory(prefix="hermes-measurement-child-") as tmp:
            root = Path(tmp)
            files = {name: root / name for name in ("ready", "continue", "done", "finish", "child", "measurement")}
            code = (
                "import pathlib,subprocess,sys,time; "
                f"child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
                f"pathlib.Path({str(files['child'])!r}).write_text(str(child.pid)); time.sleep(60)"
            )
            measurement = run_measured_worker(
                [sys.executable, "-c", code], cwd=root, env=None,
                ready_file=files["ready"], continue_file=files["continue"],
                done_file=files["done"], finish_file=files["finish"],
                sample_interval_ms=10, measurement_file=files["measurement"], timeout_seconds=0.3,
            )
            child_pid = int(files["child"].read_text(encoding="utf-8"))
            persisted = json.loads(files["measurement"].read_text(encoding="utf-8"))

        self.assertTrue(measurement["timed_out"])
        self.assertEqual(measurement["worker_exit_code"], persisted["worker_exit_code"])
        self.assertTrue(measurement["worker_exited_normally"] is False)
        with self.assertRaises(psutil.NoSuchProcess):
            psutil.Process(child_pid).status()

    def test_synthetic_worker_receipt_ram_timing_and_exit_are_collected(self):
        fixture = Path(__file__).with_name("measurement_fixture.py")
        with tempfile.TemporaryDirectory(prefix="hermes-measurement-fixture-") as tmp:
            root = Path(tmp)
            files = {name: root / name for name in ("ready", "continue", "done", "finish", "receipt", "measurement")}
            command = [sys.executable, str(fixture)]
            for flag, name in (("--ready", "ready"), ("--continue", "continue"), ("--done", "done"),
                               ("--finish", "finish"), ("--receipt", "receipt")):
                command.extend((flag, str(files[name])))
            support_code = "import time; b=bytearray(8*1024*1024); [b.__setitem__(i,1) for i in range(0,len(b),4096)]; time.sleep(60)"
            support = subprocess.Popen([sys.executable, "-c", support_code])
            try:
                measurement = run_measured_worker(
                    command, cwd=root, env=None, ready_file=files["ready"], continue_file=files["continue"],
                    done_file=files["done"], finish_file=files["finish"], supporting_pids=(support.pid, support.pid),
                    sample_interval_ms=20, measurement_file=files["measurement"])
            finally:
                support.terminate()
                support.wait(timeout=5)
            worker = json.loads(files["receipt"].read_text(encoding="utf-8"))
            with self.assertRaisesRegex(RuntimeError, "synthetic report failure"):
                raise RuntimeError("synthetic report failure")
            persisted_measurement = json.loads(files["measurement"].read_text(encoding="utf-8"))
            receipt = assemble_worker_receipt(measurement, worker, synthetic=True)
            incomplete_live = assemble_worker_receipt(measurement, worker)

        self.assertTrue(receipt["synthetic"])
        self.assertTrue(receipt["receipt_complete"])
        self.assertFalse(incomplete_live["receipt_complete"])
        self.assertEqual(measurement["worker_exit_code"], 0)
        self.assertTrue(measurement["worker_exited_normally"])
        self.assertGreater(measurement["end_to_end_ms"], 250)
        self.assertGreater(measurement["peak"]["worker_working_set_bytes"], 0)
        self.assertGreater(measurement["peak"]["supporting_working_set_bytes"], 0)
        self.assertGreaterEqual(measurement["peak"]["supporting_process_count"], 1)
        self.assertGreaterEqual(measurement["peak"]["combined_working_set_bytes"],
                                measurement["peak"]["worker_working_set_bytes"])
        self.assertEqual(measurement["sampling_interval_ms"], 20)
        self.assertEqual(persisted_measurement["worker_exit_code"], 0)
        self.assertEqual(persisted_measurement["peak"], measurement["peak"])
        self.assertTrue(persisted_measurement["process_peak_working_sets"])
        process_roles = {p["role"] for p in persisted_measurement["process_peak_working_sets"]}
        self.assertIn("agent_worker", process_roles)
        self.assertIn("supporting_process", process_roles)
        self.assertIsNotNone(measurement["measurement_started_at"])
        self.assertIsNotNone(measurement["measurement_stopped_at"])


if __name__ == "__main__":
    unittest.main()
