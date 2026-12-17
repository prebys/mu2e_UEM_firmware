"""Failure paths and provenance checks without a vendor installation."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import build
import regression as reg
import regression_fifo as fifo


class RegressionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name) / "candidate"
        with redirect_stdout(io.StringIO()):
            build.prepare(self.out, False)

    def test_required_status_and_scope(self):
        for mode, states, code, qualification in (
            ("candidate", ["PASS"], 0, "AUTOMATED_PASS"),
            ("candidate", ["PASS", "SKIP"], 77, "INCOMPLETE"),
            ("candidate", ["UNAVAILABLE", "FAIL"], 1, "BLOCKED"),
            ("offline", ["UNAVAILABLE"], 77, "INCOMPLETE"),
            ("reports", ["PASS", "SKIP"], 0, "NOT_EVALUATED"),
        ):
            result = reg.verdict(mode, {i: {"status": state} for i, state in enumerate(states)})
            self.assertEqual((result[0], result[2]), (code, qualification))

    def test_diagnostic_compilation_continues(self):
        launch = Mock(return_value=77)
        with patch.dict(os.environ, GHDL=str(self.out / "no-ghdl")), \
                patch.object(reg.sims, "run_offline", return_value={"link": ("FAIL", "injected")}), \
                redirect_stdout(io.StringIO()):
            code = reg.candidate(self.out, None, launch)
        launch.assert_called_once_with(self.out, None)
        data = json.loads((self.out / "regression/results.json").read_text())
        self.assertEqual((code, data["qualification"]), (1, "BLOCKED"))
        self.assertEqual(data["checks"]["implementation"]["status"], "UNAVAILABLE")

    def test_staged_source_and_bitfile_tampering(self):
        reg.inputs(self.out, self.out)
        (self.out / "src/hdl/recycled_peak.vhd").write_text("invalid")
        with self.assertRaisesRegex(ValueError, "checksum"):
            reg.inputs(self.out, self.out)
        bit = self.out / f"{build.TOP}.bit"
        bit.write_bytes(b"image")
        (self.out / "prune-unused-amc-tx.tcl").touch()
        reports = self.out / "reports"
        (reports / "bitstream-complete").write_text("Vivado 2025.2, JESD native")
        for name in ("products.sha256", "bitstream-result.txt"):
            (reports / name).write_text(f"{build.digest(bit)}  {bit.name}\n")
        evidence = {"build_input": "JESD mode native"}
        reg.image(self.out, evidence)
        bit.write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            reg.image(self.out, evidence)

    def test_staged_constraints_must_have_receipt(self):
        manifest = self.out / "inputs.tsv"
        xdc = self.out / "src/constraints/imports/timing_fmc228_pcie.xdc"
        before = build.digest(xdc)
        xdc.write_bytes(xdc.read_bytes() + b"\n# test\n")
        manifest.write_text(manifest.read_text().replace(before, build.digest(xdc)))
        with self.assertRaisesRegex(ValueError, "unrecorded"):
            reg.inputs(self.out, self.out)
        with (self.out / "build-input.txt").open("a") as receipt:
            print("staged PCS v17 clock-group XDC", build.digest(xdc), file=receipt)
        reg.inputs(self.out, self.out)

    def test_wrong_version_does_not_turn_a_tool_gap_into_a_failure(self):
        (self.out / "reports/vivado-version.txt").write_text("Vivado v2024.1")
        self.assertEqual(reg.record_build(self.out, {"mode": "candidate"})[0], "UNAVAILABLE")
        with self.assertRaisesRegex(ValueError, "wrong Vivado"):
            reg.record_build(self.out, {"mode": "reports"})

    def test_fifo_boundaries(self):
        good = {"width": 8000, "wr_edges": 2, "rd_edges": 1, "gap": 48000, "blocked": False, "write": 240000, "read": 240000}
        self.assertEqual(fifo.violations(good), [])
        for field, value, expected in (("width", 7999, "width"), ("rd_edges", 0, "width"),
                                       ("wr_edges", 0, "width"), ("gap", 47999, "gap"),
                                       ("write", -1, "write"), ("read", 239999, "read"),
                                       ("blocked", True, "full")):
            self.assertEqual(fifo.violations({**good, field: value}), [expected])
        log = self.out / "missing.log"
        log.write_text("GATE_START 1 100\n")
        with self.assertRaisesRegex(ValueError, "12 FIFOs"):
            fifo.pulses(log)


if __name__ == "__main__":
    unittest.main()
