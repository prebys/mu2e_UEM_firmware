"""Offline tests of the build's actual input manifest and upgrade audit."""
import json
from pathlib import Path
import re
import runpy
import tempfile
import unittest
from xml.etree import ElementTree as ET

import audit_ip
import build


class CandidateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "candidate"
        build.prepare(self.out, False)

    def test_staged_manifest_against_selected_filesets(self):
        contract = runpy.run_path(str(build.ROOT / "tests/baseline/contracts/check.py"))
        xpr = contract["XPR"]
        tree = ET.parse(xpr)
        run = tree.find(".//Run[@Id='synth_1']")
        filesets = {s.get("Name"): s for s in tree.findall(".//FileSet")}
        expected = []
        for fs in filesets.values():
            for f in fs.findall("File"):
                path = f.get("Path")
                library = "-"
                if fs is filesets[run.get("SrcSet")]:
                    if path.endswith(".elf"):
                        if not contract["values"](f, "ScopedToRef") or not contract["enabled"](f, "implementation"):
                            continue
                        role = "elf"
                    elif contract["enabled"](f, "synthesis"):
                        role = {".coe": "coe", ".vhd": "vhdl"}[Path(path).suffix]
                        if role == "vhdl":
                            library = next(iter(contract["values"](f, "Library")), "xil_defaultlib")
                    else:
                        continue
                elif fs is filesets[run.get("ConstrsSet")]:
                    role = "xdc"
                elif fs.get("Type") == "BlockSrcs" and path.endswith(".xci"):
                    role = "ip"
                else:
                    continue
                src = contract["path_of"](f)
                rel = src.relative_to(build.SRC)
                expected.append([role, library, str(rel), build.digest(src)])
                self.assertEqual(build.digest(self.out / "src" / rel), build.digest(src))
        self.assertEqual(list(build.rows()), expected)
        files = [p for p in (self.out / "src").rglob("*") if p.is_file()]
        self.assertEqual(len(files), len(expected))
        self.assertFalse(list(self.out.rglob("*.dcp")))
        for p in (self.out / "reports/original").glob("*.xci"):
            contract["check_xci"](p)
        contract["wiring"]({p.name: p for p in files if p.suffix == ".vhd"})

    def test_amc_lane_ports(self):
        top = (self.out / f"src/hdl/{build.TOP}.vhd").read_text().lower()
        entity = top.split(f"end {build.TOP};", 1)[0]
        ports = re.findall(r"^\s*(amc_[tr]x\d+_[pn])\s*:\s*(in|out)\b", entity, re.M)
        expected = [(f"amc_rx{lane}_{pin}", "in") for lane in (0, 4, 5, 6, 7) for pin in "pn"]
        expected.extend((f"amc_tx0_{pin}", "out") for pin in "pn")
        self.assertCountEqual(ports, expected)

    def test_led_timing(self):
        rel = "constraints/imports/timing_fmc228_pcie.xdc"
        original = (build.SRC / rel).read_text().splitlines()
        build.stage_timing(self.out, retarget_pcs_clock=False)
        xdc = self.out / "src" / rel
        staged = xdc.read_text().splitlines()
        expected = [line for line in original if "nuled" not in line]
        expected.append("set_false_path -to [get_ports {nuled[*]}]")
        self.assertEqual([line for line in staged if not line.startswith("#")],
                         [line for line in expected if not line.startswith("#")])
        manifest = (self.out / "inputs.tsv").read_text().splitlines()
        self.assertIn(f"xdc\t-\t{rel}\t{build.digest(xdc)}", manifest)

    def test_retained_products(self):
        out = self.out.parent / "retained"
        build.prepare(out, True)
        dcps = list(out.rglob("*.dcp"))
        self.assertEqual([p.stem for p in dcps], [build.JESD])
        self.assertEqual(build.digest(dcps[0]), audit_ip.PHY_DCP)
        xci = dcps[0].with_suffix(".xci")
        ref, _, _ = audit_ip.legacy(xci)
        evidence = out / f"reports/{build.JESD}.tsv"
        evidence.write_text(f"IP_FILE\t{xci}\nIPDEF\t{ref}\nIS_LOCKED\t1\nRETAINED_DCP\t{dcps[0]}\n")
        errors = []
        audit_ip.compare_core(out, build.JESD, "jesd204_adc", "retained", [], errors)
        self.assertEqual(errors, [])
        dcps[0].write_bytes(b"wrong checkpoint")
        audit_ip.compare_core(out, build.JESD, "jesd204_adc", "retained", [], errors)
        self.assertIn("DCP changed", errors[0])

    def test_upgrade_audit(self):
        # Synthetic modern XCI/object pairs exercise the checker, never vendor evidence.
        # The port oracle is the separately tracked 2016.2 per-core synthesis stub.
        for name in audit_ip.COMPONENTS:
            p = self.out / f"src/ip/{name}/{name}.xci"
            vlnv, original, _ = audit_ip.legacy(p)
            props = {"IP_FILE": str(p), "IPDEF": vlnv, "IS_LOCKED": "0"}
            props.update({"CONFIG." + k: v for k, v in original.items()})
            (self.out / f"reports/{name}.tsv").write_text("".join(f"{k}\t{v}\n" for k, v in props.items()))
            stub = (build.SRC / f"ip/{name}/{name}_stub.vhdl").read_text().lower()
            ports = {}
            for port, direction, left, right in re.findall(
                r"^\s*(\w+)\s*:\s*(in|out)\s+std_logic(?:_vector\s*\(\s*(\d+)\s+(?:to|downto)\s+(\d+)\s*\))?",
                stub, re.M,
            ):
                ports[port] = [{"direction": direction, "size_left": left, "size_right": right}]
            project = {"DEVICE": "xc7k420t", "PACKAGE": "ffg1156", "SPEEDGRADE": "-2"}
            sections = {"project_parameters": project, "runtime_parameters": {"SWVERSION": "2025.2"},
                        "component_parameters": original}
            params = {s: {k: [{"value": v}] for k, v in pairs.items()} for s, pairs in sections.items()}
            p.write_text(json.dumps({"ip_inst": {"component_reference": vlnv, "xci_name": name,
                                                 "parameters": params, "boundary": {"ports": ports}}}))
        audit_ip.audit(self.out, "native")
        p = self.out / "src/ip/jesd204_phy_1/jesd204_phy_1.xci"
        d = json.loads(p.read_text())
        d["ip_inst"]["parameters"]["component_parameters"]["C_LANES"][0]["value"] = "2"
        d["ip_inst"]["boundary"]["ports"]["rxp_in"][0]["size_left"] = "1"
        p.write_text(json.dumps(d))
        live = self.out / "reports/gig_ethernet_pcs_pma_0.tsv"
        live.write_text(live.read_text().replace("CONFIG.RxGmiiClkSrc\tTXOUTCLK", "CONFIG.RxGmiiClkSrc\tRXOUTCLK"))
        fifo = self.out / "reports/peakhigh_fifo.tsv"
        fifo.write_text(fifo.read_text().replace("CONFIG.synchronization_stages\t2",
                                                 "CONFIG.synchronization_stages\t3"))
        base = self.out / "reports/original/microblaze_mcs_0.xci"
        (self.out / "src/ip/microblaze_mcs_0" / base.name).write_bytes(base.read_bytes())
        with self.assertRaises(ValueError) as failure:
            audit_ip.audit(self.out, "native")
        for fragment in ("C_LANES", "port rxp_in", "RxGmiiClkSrc", "synchronization_stages",
                         "still points at the original XCI"):
            self.assertIn(fragment, str(failure.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
