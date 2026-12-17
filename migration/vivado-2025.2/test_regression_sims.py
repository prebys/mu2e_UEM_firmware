"""Exercise the simulation runner without HDL tools or generated products."""
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import regression_sims as sims


class SimulationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name)

    def test_requires_exit_zero_and_complete_scoreboard(self):
        for name, program, expected in (
            ("silent", "pass", "FAIL"),
            ("partial", "print('DONE')", "FAIL"),
            ("nonzero", "print('DONE DONE')\nraise SystemExit(1)", "FAIL"),
            ("complete", "assert __debug__\nprint('DONE DONE')", "PASS"),
        ):
            script = self.out / f"{name}.py"
            script.write_text(program)
            with patch.dict(os.environ, PYTHONOPTIMIZE="1"):
                status, _ = sims._run(self.out, name, [sys.executable, script], {"DONE": 2})
            self.assertEqual(status, expected, name)

    def test_quick_and_missing_tools(self):
        with patch.dict(os.environ, GHDL=str(self.out / "absent")), \
                patch.object(sims, "_run", return_value=("PASS", "")) as run:
            checks = sims.run_offline(self.out, full=False)
            self.assertCountEqual([c.args[1] for c in run.call_args_list], ["candidate", "replay_upload"])
            self.assertEqual(checks["candidate"][0], "PASS")
            self.assertEqual(checks["replay_upload"][0], "PASS")
            self.assertEqual(checks["replay_depth"][0], "UNAVAILABLE")
            self.assertEqual(checks["udp"][0], "SKIP")
            self.assertEqual(checks["link"][0], "UNAVAILABLE")
            self.assertEqual(checks["overlap"][0], "UNAVAILABLE")
        vendor = sims.run_vendor(self.out, self.out, None)
        self.assertEqual([s for s, _ in vendor.values()], ["UNAVAILABLE", "UNAVAILABLE"])

    def test_overlap_required_even_in_quick_mode(self):
        for full in (False, True):
            with patch("shutil.which", return_value="ghdl"), \
                    patch.object(sims, "_run", return_value=("PASS", "")) as run:
                checks = sims.run_offline(self.out, full=full)
                self.assertEqual(checks["overlap"][0], "PASS")
                jobs = {call.args[1]: call.args for call in run.call_args_list}
                self.assertIn("--sample-replay", jobs["link"][2])
                self.assertIn("--observe-fifo", jobs["link"][2])
                self.assertEqual(jobs["link"][3]["GMII phase "], 24 if full else 6)
                self.assertEqual(jobs["replay_depth"][3]["35975 comparisons"], 1)
                calls = [c for c in run.call_args_list if c.args[1] == "overlap"]
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0].args[3], {"PASS overlap ": 128, "PASS 39 reset spacing": 1,
                                                   "PASS capacity 16383 heights 10922 areas": 1})

    def test_xsim_recovery_requires_eight_distinct_phases(self):
        parse = runpy.run_path(str(sims.TESTS / "sim_compare/fifo/run.py"))["recovery_cycles"]
        rows = [f"FIFO_RECOVERY_PASS phase_ps={ps} cold=20 occupied=19 rearmed=60"
                for ps in range(500, 8000, 1000)]
        log = "\n".join(rows)
        self.assertEqual(parse(log)[7500]["rearmed"], 60)
        for broken in ("\n".join(rows[1:]), log + "\n" + rows[0], log.replace("=60", "=61"),
                       log.replace("=20", "=0"), log.replace("cold=", "lost=")):
            with self.assertRaises(ValueError):
                parse(broken)

    def test_xsim_results_must_match_candidate_ip(self):
        inputs = {}
        audit = {}
        for core in ("fifo_generator_0", "peakhigh_fifo", "sumarea_fifo"):
            ip = self.out / "src/ip" / core
            (ip / "sim").mkdir(parents=True)
            (ip / f"{core}.xci").touch()
            (ip / f"sim/{core}.v").touch()
            inputs[core] = {"xci_sha256": "a" * 64}
            audit[core] = {"sha256": "a" * 64}
        (self.out / "reports").mkdir()
        (self.out / "reports/ip-comparison.json").write_text(json.dumps({"ips": audit}))
        result = self.out / "fifo-behavioral/results.json"
        result.parent.mkdir()
        with patch("shutil.which", return_value="tool"), patch.object(sims, "_run", return_value=("PASS", "")):
            for digest, expected in (("a" * 64, "PASS"), ("b" * 64, "FAIL")):
                inputs["peakhigh_fifo"]["xci_sha256"] = digest
                result.write_text(json.dumps({"inputs": inputs}))
                checks = sims.run_vendor(self.out, self.out, self.out / "bin/vivado")
                self.assertEqual(checks["fifo-behavioral"][0], expected)
                self.assertEqual(checks["fifo-synthesized"][0], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
