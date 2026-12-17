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

    def test_failed_tests_prevent_compilation(self):
        launch = Mock(return_value=77)
        with patch.dict(os.environ, GHDL=str(self.out / "no-ghdl")), \
                patch.object(reg.sims, "run_offline", return_value={"link": ("FAIL", "injected")}), \
                redirect_stdout(io.StringIO()):
            code = reg.candidate(self.out, None, launch)
        launch.assert_not_called()
        data = json.loads((self.out / "regression/results.json").read_text())
        self.assertEqual((code, data["qualification"]), (1, "BLOCKED"))
        self.assertEqual(data["checks"]["implementation"]["status"], "FAIL")

    def test_staged_source_and_bitfile_tampering(self):
        reg.inputs(self.out, self.out)
        (self.out / "src/hdl/recycled_peak.vhd").write_text("invalid")
        with self.assertRaisesRegex(ValueError, "checksum"):
            reg.inputs(self.out, self.out)
        bit = self.out / f"{build.TOP}.bit"
        bit.write_bytes(b"image")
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

    def test_gtx_build_without_legacy_phy(self):
        out = self.out.parent / "native-gtx"
        build.prepare(out, False, gtx=True)
        build.stage_timing(out, True)
        reg.inputs(out, out)
        self.assertEqual(len(list((out / "src").rglob("*.xci"))), 5)
        self.assertFalse(list(out.rglob("*.dcp")))
        self.assertFalse((out / "src/ip" / build.JESD).exists())
        hdl = out / "src/hdl"
        self.assertIn("entity work.uem_cgs", (hdl / "jesd204_adc.vhd").read_text())
        card = (hdl / "fmc228_interface.vhd").read_text()
        self.assertEqual(card.count("entity work.uem_cgs_reset"), 1)
        self.assertEqual(card.count("reset_core => cgs_reset_core"), 2)
        self.assertNotIn("AlignChar", (hdl / "ilas.vhd").read_text())
        self.assertIn("use_sample_replay", (hdl / "top_fmc228_pcie.vhd").read_text())
        for path in ("uem_cgs.vhd", "ilas.vhd", "jesd204_adc.vhd", "fmc228_interface.vhd"):
            original = (hdl / path).read_bytes()
            (hdl / path).write_bytes(original + b"-- changed")
            with self.assertRaisesRegex(ValueError, "checksum"):
                reg.inputs(out, out)
            (hdl / path).write_bytes(original)
        with self.assertRaisesRegex(ValueError, "single JESD"):
            build.prepare(out, True, gtx=True)

    def test_wrong_version_does_not_turn_a_tool_gap_into_a_failure(self):
        (self.out / "reports/vivado-version.txt").write_text("Vivado v2024.1")
        self.assertEqual(reg.record_build(self.out, {"mode": "candidate"})[0], "UNAVAILABLE")
        with self.assertRaisesRegex(ValueError, "wrong Vivado"):
            reg.record_build(self.out, {"mode": "reports"})

    def test_archive_requires_its_own_committed_manifest(self):
        # Simulate a previously pinned detector. Only its own archived receipt
        # may verify it. Editing the delivered pins or bytes must still fail.
        manifest = self.out / "inputs.tsv"
        before = manifest.read_text()
        src = self.out / "src/hdl/recycled_peak.vhd"
        current = build.digest(src)
        src.write_bytes(b"-- earlier detector")
        earlier = before.replace(current, build.digest(src))
        manifest.write_text(earlier)
        with self.assertRaisesRegex(ValueError, "unrecorded"):
            reg.inputs(self.out, self.out)
        with patch.object(reg.subprocess, "check_output", return_value=earlier):
            reg.inputs(self.out, self.out, archived=True)
            src.write_bytes(b"-- tamper")
            with self.assertRaisesRegex(ValueError, "checksum"):
                reg.inputs(self.out, self.out, archived=True)
        with patch.object(reg.subprocess, "check_output", return_value=before), \
                self.assertRaisesRegex(ValueError, "unrecorded"):
            reg.inputs(self.out, self.out, archived=True)

    def test_overlap_detects_erosion_before_full_mask(self):
        # A correct write alone must not hide an early producer pulse.
        log = self.out / "trial.log"
        events = ["GATE_START 1 1000", "HEIGHT_VALID 1 89000", "AREA_VALID 1 113000"]
        for part, when in (("peakhighfifo_imp", 265000), ("banks(0)", 265000), ("banks(1)", None)):
            events += [f"FIFO_PIN {part} 1000 assert", f"FIFO_PIN {part} 25000 release 6 3"]
            if when:
                events.append(f"FIFO_PIN {part} {when} write")
            events.append(f"FIFO_PIN {part} 320000 read")
        good = "\n".join(events)
        with patch.object(fifo, "BOUNDARY", {"early-49": ([22], [28])}):
            log.write_text(good)
            self.assertEqual(len(fifo.overlap_trace(log, 24000)), 3)
            with self.assertRaisesRegex(ValueError, "first write"):
                fifo.overlap_trace(log, 24000, full_ps=272000)
            for old, new, why in (("HEIGHT_VALID 1 89000", "HEIGHT_VALID 1 85000", "HEIGHT_VALID"),
                                  ("AREA_VALID 1 113000", "AREA_VALID 1 109000", "AREA_VALID"),
                                  ("GATE_START 1 1000", "GATE_START 1 5000", "GATE_START"),
                                  ("25000 release", "21000 release", "wrong reset"),
                                  ("release 6 3", "release 6 0", "wrong reset"),
                                  ("FIFO_PIN peakhighfifo_imp 265000 write", "", "first write"),
                                  ("265000 write", "264999 write", "first write"),
                                  ("265000 write", "269000 write", "first write"),
                                  ("320000 read", "264999 read", "unsafe read"),
                                  ("banks(1)", "banks(0)", "expected exactly")):
                log.write_text(good.replace(old, new))
                with self.assertRaisesRegex(ValueError, why):
                    fifo.overlap_trace(log, 24000)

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
