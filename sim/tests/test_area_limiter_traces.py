"""Retry the study's RTL and mapped simulations in a retained suite directory."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SIM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM / "bin"))
from loadmod import load_module

study = load_module("area_study", SIM / "area-limiter-study/harness/run-study.py")
HAS_ICARUS = shutil.which("iverilog") and shutil.which("vvp")


class StudyTraceTest(unittest.TestCase):
    def check_retry(self, simulate, depth):
        cycles, _ = study.build_program(study.SEED)
        reads = cycles[:20]  # ID and parameter reads after reset
        idle = [cycles[0]] * len(reads)
        expected = study.model_trace(reads, depth)
        previous = study.model_trace(idle, depth)
        self.assertNotEqual(previous, expected)

        with tempfile.TemporaryDirectory() as tmp:
            suite = Path(tmp) / ("nested-" + "x" * 128)
            suite.mkdir()
            self.assertEqual(simulate(idle, suite), previous)
            self.assertEqual(simulate(reads, suite), expected)

    @unittest.skipUnless(HAS_ICARUS, "requires iverilog and vvp")
    def test_rtl_retry(self):
        self.check_retry(lambda c, d: study.rtl_trace_rtl(
            c, d, study.HARNESS / "variant_fifo2.v"), depth=2)

    @unittest.skipUnless(HAS_ICARUS, "requires iverilog and vvp")
    def test_gate_retry(self):
        try:
            libs_ref = study.resolve_liberty().parents[2]
        except SystemExit:
            self.skipTest("requires the study's sky130A PDK")
        self.check_retry(lambda c, d: study.gate_cosim.gate_trace(
            c, d, study.ada.COMMITTED_NETLIST, libs_ref)[0], depth=4)

    def test_zero_exit_cannot_validate_stale_or_incomplete_output(self):
        cycles = [(0, 0, 0, 0, 0, 0, 0)]
        completion = "tb_trng_digital: 1 cycles transcribed"
        with tempfile.TemporaryDirectory() as tmp:
            suite = Path(tmp)
            obs = suite / "rtl-observations.txt"
            for stdout, output, error in (
                ("FATAL: could not open stimulus/observation file", None, RuntimeError),
                (completion, None, FileNotFoundError),
                (completion, "", RuntimeError),
            ):
                with self.subTest(stdout=stdout, output=output):
                    obs.write_text("old observation\n")

                    def simulate(args, *, cwd, **kwargs):
                        self.assertEqual(cwd, suite)
                        self.assertEqual(args, ["vvp", "tb.vvp", "+stim=stimulus.txt",
                                                "+obs=rtl-observations.txt"])
                        self.assertFalse(obs.exists())
                        if output is not None:
                            obs.write_text(output)
                        return subprocess.CompletedProcess(args, 0, stdout, "")

                    with patch.object(subprocess, "run", side_effect=simulate):
                        with self.assertRaises(error):
                            study.rtl_cosim.transcribe(cycles, suite / "tb.vvp", obs.name)


if __name__ == "__main__":
    unittest.main()
