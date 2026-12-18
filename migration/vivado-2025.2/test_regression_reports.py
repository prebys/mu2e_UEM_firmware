"""Small synthetic Vivado fixtures exercise the parser without a vendor installation."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import audit_ip
import build
import regression_reports as reports


class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.r = self.out / "reports"
        self.r.mkdir()

    def status(self, name, expected, **options):
        state, reason = reports.check_reports(self.out, **options)[name]
        self.assertEqual(state, expected, reason)

    def test_missing_versus_malformed(self):
        self.assertEqual({s for s, _ in reports.check_reports(self.out).values()}, {"UNAVAILABLE"})
        for path in ("timing.rpt", "route.rpt", "drc.rpt", "ip-comparison.json", "monitor.mmi"):
            (self.r / path).touch()
        for key in ("timing", "route", "drc", "ip", "monitor"):
            self.status(key, "FAIL")

    def test_diagnostic_id_must_match_detector(self):
        log = self.out / "project/uem.runs/synth_1/runme.log"
        log.parent.mkdir(parents=True)
        (self.out / "inputs.tsv").write_text((build.HERE / "inputs.tsv").read_text())
        self.assertIn("1797552029 : 1797535646", (build.HERE / "build.tcl").read_text())
        for number, expected in (("1797535646", "PASS"), ("1797552029", "FAIL"), ("1797535645", "FAIL"),
                                 ("1797534747", "FAIL"), ("1797533579", "FAIL"), ("1797442437", "FAIL")):
            log.write_text(f"Command: synth_design -top {build.TOP} -part xc7k420tffg1156-2 -verbose\n"
                           "Parameter experimental_gate_ack bound to: 1\nParameter use_recycled_v2 bound to: 1\n"
                           "Parameter use_sample_replay bound to: 1\n"
                           f"Parameter uem_build_id bound to: {number}\n")
            self.status("synthesis", expected)
        manifest = self.out / "inputs.tsv"
        manifest.write_text("".join("\t".join(row) + "\n" for row in build.gtx_rows(build.rows())))
        log.write_text(log.read_text().replace("1797442437", "1797535645"))
        self.status("synthesis", "FAIL")
        log.write_text(log.read_text().replace("1797535645", "1797552029"))
        self.status("synthesis", "PASS")
        log.write_text(log.read_text().replace("use_sample_replay bound to: 1", "use_sample_replay bound to: 0"))
        self.status("synthesis", "FAIL")

    def test_timing(self):
        template = """Design State : Routed
checking no_clock (0)
checking unconstrained_internal_endpoints (1)
checking no_input_delay (0)
checking no_output_delay (0)
| Design Timing Summary
| ---------------------
 WNS(ns) TNS(ns) WHS(ns) THS(ns) WPWS(ns) TPWS(ns)
 ----- -----
 {}
All user specified timing constraints are met.
"""
        row = "0.011 0 0 111 0.032 0 0 111 0.125 0 0 222"
        path = self.r / "timing.rpt"
        path.write_text(template.format(row))
        self.status("timing", "PASS")
        for field, wrong in ((0, "-0.014"), (2, "1"), (4, "-0.032"), (8, "nan"), (9, "-1"), (11, "0")):
            fields = row.split()
            fields[field] = wrong
            path.write_text(template.format(" ".join(fields)))
            self.status("timing", "FAIL")

    def test_route_clocks_drc(self):
        (self.r / "cdc.rpt").write_text("CDC-7   Critical    2  Unknown circuitry\n")
        for key, name, text, good, bad in (
            ("route", "route.rpt", ("# of routable nets... : 10 :\n# of fully routed nets... : 10 :\n"
             "# of nets with routing errors.. : 0 :"), "errors.. : 0", "errors.. : 1"),
            ("clocks", "clocks.rpt", ("fmc228_dclkout0_p 4.000 {0 2}\n"
             "clk_out1_gig_ethernet_pcs_pma_0_clk_wiz_0 8.000 {0 4}"), "8.000", "4.000"),
            ("drc", "drc.rpt", ("Design State : Fully Routed\nReport DRC\nChecks found: 1\n"
             "| BUFC-1 | Warning | IO | 1 |"), "Warning", "Critical Warning"),
        ):
            path = self.r / name
            path.write_text(text)
            self.status(key, "PASS")
            path.write_text(text.replace(good, bad))
            self.status(key, "FAIL")

    def test_fifo_reset_drift(self):
        names = {"gig_ethernet_pcs_pma_0": "gig_ethernet_pcs_pma:17.0",
                 "microblaze_mcs_0": "microblaze_mcs:3.0", build.JESD: "jesd204_phy:3.1"}
        ips = {name: {"release": "2025.2", "locked": "0",
                      "to": "xilinx.com:ip:" + names.get(name, "fifo_generator:13.2")}
               for name in audit_ip.COMPONENTS}
        (self.r / "ip-comparison.json").write_text(json.dumps({"ips": ips, "errors": []}))
        (self.out / "build-input.txt").write_text("JESD mode native\n")
        for name, entry in ips.items():
            path = self.r / f"{name}.tsv"
            path.write_text(f"IPDEF\t{entry['to']}\nIS_LOCKED\t0\n")
            if "fifo" in name:
                path.write_text(path.read_text() + "CONFIG.Fifo_Implementation\tIndependent_Clocks_Block_RAM\n"
                                "CONFIG.Reset_Type\tAsynchronous_Reset\nCONFIG.Enable_Reset_Synchronization\ttrue\n"
                                "CONFIG.synchronization_stages\t2\nCONFIG.Enable_Safety_Circuit\tfalse\n"
                                "CONFIG.Full_Flags_Reset_Value\t1\nCONFIG.Reset_Pin\ttrue\nCONFIG.INTERFACE_TYPE\tNative\n"
                                "CONFIG.Performance_Options\tStandard_FIFO\n")
        self.status("ip", "PASS")
        path = self.r / "sumarea_fifo.tsv"
        original = path.read_text()
        for before, after in (("false", "true"), ("13.2", "13.1"), ("IS_LOCKED\t0", "IS_LOCKED\t1"),
                              ("Value\t1", "Value\t0")):
            path.write_text(original.replace(before, after))
            self.status("ip", "FAIL")

    def test_reapply_and_recheck(self):
        bit = self.out / f"{build.TOP}.bit"
        bit.write_bytes(b"\x00\x01X\x00\x01a\x00\x01Ab\x00\x01Bc\x00\x01Cd\x00\x01De\x00\x00\x00\x02OK")
        (self.r / "monitor.mmi").write_text("test map")
        elf = self.out / reports.ELF
        elf.parent.mkdir(parents=True)
        elf.write_bytes((build.SRC / reports.ELF.relative_to("src")).read_bytes())

        def fake_tool(command, **kwargs):
            (kwargs["cwd"] / "updatemem.log").write_text("updatemem v2025.2 (test)\nupdate_mem completed successfully")
            command[-1].write_bytes(bit.read_bytes().replace(b"A", b"Z")[:-2] + updated)

        with patch("shutil.which", return_value="/test/updatemem"), patch("subprocess.run", fake_tool):
            updated = b"NO"
            self.status("monitor_payload", "FAIL", reapply=True)
            (self.out / "verification").rename(self.out / "mismatch")
            updated = b"OK"
            self.status("monitor_payload", "PASS", reapply=True)
        self.status("monitor_payload", "PASS")
        bit.write_bytes(bit.read_bytes()[:-2] + b"NO")
        self.status("monitor_payload", "FAIL")


if __name__ == "__main__":
    unittest.main()
