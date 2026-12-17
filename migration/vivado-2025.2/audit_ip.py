"""Compare each Vivado IP object and its actual XCI to the original customization."""
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET

JESD = "jesd204_phy_1"
PHY_DCP = "55feccba3f565d912c8daf51c7ff36f6a09425a689cda522e7268cda18b1b186"
COMPONENTS = {
    "gig_ethernet_pcs_pma_0": "top_fmc228_pcie", "microblaze_mcs_0": "top_fmc228_pcie",
    JESD: "jesd204_adc", "fifo_generator_0": "fmc228_interface",
    "peakhigh_fifo": "peakfinding", "sumarea_fifo": "peakfinding",
}


def legacy(path):
    tree = ET.parse(path)
    ref = tree.find(".//{*}componentRef")
    spirit = "{http://www.spiritconsortium.org/XMLSchema/SPIRIT/1685-2009}"
    xilinx = "{http://www.xilinx.com}"
    vlnv = ":".join(ref.get(spirit + k) for k in ("vendor", "library", "name", "version"))
    values = {v.get(spirit + "referenceId"): v.text or ""
              for v in tree.findall(".//{*}configurableElementValue")}
    params = {k.removeprefix("PARAM_VALUE."): v for k, v in values.items() if k.startswith("PARAM_VALUE.")}
    user = {e.get(xilinx + "referenceId").removeprefix("PARAM_VALUE.")
            for e in tree.findall(".//{*}configElementInfo")
            if e.get(xilinx + "valueSource") == "user" and e.get(xilinx + "referenceId").startswith("PARAM_VALUE.")}
    return vlnv, params, user


def equal(old, new):
    if old is None or new is None:
        return old is new
    old = {"true": "1", "false": "0"}.get(old.casefold(), old.casefold())
    new = {"true": "1", "false": "0"}.get(new.casefold(), new.casefold())
    if old == new:
        return True
    try:
        return Decimal(old) == Decimal(new)
    except InvalidOperation:
        return False


def check_ports(text, name, ports):
    text = re.sub(r"--[^\n]*", "", text.lower())
    decl = re.search(rf"\bcomponent\s+{re.escape(name)}\b(.*?)end\s+component", text, re.S)
    if not decl:
        raise ValueError(f"missing active VHDL component {name}")
    expected = {}
    for port, direction, left, right in re.findall(
        r"(\w+)\s*:\s*(in|out)\s+std_logic(?:_vector\s*\(\s*(\d+)\s+(?:downto|to)\s+(\d+)\s*\))?",
        decl[1],
    ):
        expected[port] = [direction, left, right]
    actual = {k.lower(): [v[0]["direction"], v[0].get("size_left", ""), v[0].get("size_right", "")]
              for k, v in ports.items()}
    if not expected or not actual:
        raise ValueError(f"missing port descriptions for {name}")
    changes = {k: [expected.get(k), actual.get(k)] for k in sorted(expected.keys() | actual.keys())
               if expected.get(k) != actual.get(k)}
    failures = [k for k in changes if k in expected or actual[k][0] != "out"]
    return changes, failures


def compare_core(out, name, source, mode, required, errors):
    reports = out / "reports"
    originals = reports / "original"
    ref, base, user = legacy(originals / f"{name}.xci")
    with (reports / f"{name}.tsv").open(newline="") as stream:
        props = dict(csv.reader(stream, delimiter="\t"))
    path = Path(props["IP_FILE"]).resolve()
    if not path.is_relative_to(out) or path.name != name + ".xci":
        raise ValueError(f"{name}: unexpected Vivado IP_FILE {path}")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    entry = {"file": str(path.relative_to(out)), "sha256": sha,
             "from": ref, "to": props["IPDEF"], "locked": props["IS_LOCKED"]}
    if name == JESD and mode == "retained":
        dcp = Path(props["RETAINED_DCP"]).resolve()
        if not dcp.is_relative_to(out) or dcp.name != name + ".dcp":
            raise ValueError(f"unexpected DCP attached to retained XCI: {dcp}")
        entry["retained_dcp"] = str(dcp.relative_to(out))
        entry["retained_dcp_sha256"] = hashlib.sha256(dcp.read_bytes()).hexdigest()
        if (path.read_bytes() != (originals / path.name).read_bytes() or ref != props["IPDEF"]
                or entry["retained_dcp_sha256"] != PHY_DCP):
            errors.append(f"{name}: retained XCI, IP definition or DCP changed")
        return entry
    # A legacy XML XCI or another untouched file cannot pass as a migrated core.
    if path.read_bytes() == (originals / path.name).read_bytes():
        errors.append(f"{name}: Vivado still points at the original XCI")
        return entry
    inst = json.loads(path.read_text())["ip_inst"]
    params = inst["parameters"]
    current = {k: v[0]["value"] for k, v in params["component_parameters"].items()}
    project = {k: v[0]["value"] for k, v in params["project_parameters"].items()}
    release = params["runtime_parameters"]["SWVERSION"][0]["value"]
    if (release != "2025.2" or inst["xci_name"] != name or props["IS_LOCKED"].lower() not in ("false", "0")
            or inst["component_reference"] != props["IPDEF"]
            or props["IPDEF"].rsplit(":", 1)[0] != ref.rsplit(":", 1)[0]
            or [project.get(k) for k in ("DEVICE", "PACKAGE", "SPEEDGRADE")] != ["xc7k420t", "ffg1156", "-2"]):
        errors.append(f"{name}: release, part, lock or IP identity mismatch")
    entry.update(release=release, revision=inst.get("ip_revision"), part=project)
    live = {p[7:].casefold(): v for p, v in props.items() if p.upper().startswith("CONFIG.")}
    entry["parameter_changes"] = {k: [base.get(k), current.get(k)]
                                  for k in sorted(base.keys() | current.keys())
                                  if not equal(base.get(k), current.get(k))}
    for k in sorted(user | set(required)):
        if not equal(base[k], current.get(k)) or not equal(base[k], live.get(k.casefold())):
            errors.append(f"{name}.{k}: expected {base[k]}, XCI {current.get(k)}, Vivado {live.get(k.casefold())}")
    changes, broken = check_ports((out / f"src/hdl/{source}.vhd").read_text(), name, inst["boundary"]["ports"])
    entry["port_changes_from_component"] = changes
    errors.extend(f"{name}: incompatible component port {k}" for k in broken)
    return entry


def wizard(out):
    # wizard.tcl checks all four lanes and live settings before generation.
    # Bind that live IP to the exact XCI delivered to this project.
    with (out / "reports/uem_gtx_rx.tsv").open(newline="") as stream:
        props = dict(csv.reader(stream, delimiter="\t"))
    path = Path(props["IP_FILE"]).resolve()
    if not path.is_relative_to(out) or path.name != "uem_gtx_rx.xci":
        raise ValueError(f"unexpected Wizard IP_FILE {path}")
    inst = json.loads(path.read_text())["ip_inst"]
    params = inst["parameters"]
    release = params["runtime_parameters"]["SWVERSION"][0]["value"]
    part = {k: v[0]["value"] for k, v in params["project_parameters"].items()}
    if (release != "2025.2" or inst["xci_name"] != "uem_gtx_rx"
            or not equal(props["IS_LOCKED"], "false")
            or props["IPDEF"] != "xilinx.com:ip:gtwizard:3.6"
            or inst["component_reference"] != props["IPDEF"] or str(inst["ip_revision"]) != "18"
            or [part.get(k) for k in ("DEVICE", "PACKAGE", "SPEEDGRADE")] != ["xc7k420t", "ffg1156", "-2"]):
        raise ValueError("unexpected GTX identity, release, part or lock state")
    return {"file": str(path.relative_to(out)), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "to": props["IPDEF"], "locked": props["IS_LOCKED"], "release": release,
            "revision": inst["ip_revision"], "part": part}


def audit(out, mode):
    reports = out / "reports"
    required = json.loads((reports / "original/required.json").read_text())
    records = {}
    errors = []
    for name, source in COMPONENTS.items():
        try:
            if name == JESD and mode == "gtx":
                records["uem_gtx_rx"] = wizard(out)
            else:
                records[name] = compare_core(out, name, source, mode, required[name], errors)
        except (OSError, ValueError, KeyError, IndexError, ET.ParseError) as exc:
            errors.append(f"{name}: cannot verify the upgraded customization: {exc}")
    (reports / "ip-comparison.json").write_text(json.dumps({"ips": records, "errors": errors}, indent=2) + "\n")
    if errors:
        raise ValueError("\n".join(errors))
    print("IP identities, serialized settings, required Vivado CONFIG values and component ports checked.")


if __name__ == "__main__":
    audit(Path.cwd(), sys.argv[1])
