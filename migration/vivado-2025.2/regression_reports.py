"""Recheck the final Vivado reports, independently of the launcher exit code."""
import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree as ET

import audit_ip
import build
from regression_fifo import RESET_CONFIG


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def bitfile(out: Path) -> Path:
    if (out / f"{build.TOP}.bit").is_file():
        return out / f"{build.TOP}.bit"
    return out / "project/uem.runs/impl_1" / f"{build.TOP}.bit"


def synthesis(reports):
    log = (reports.parent / "project/uem.runs/synth_1/runme.log").read_text()
    require(f"Command: synth_design -top {build.TOP} -part xc7k420tffg1156-2 " in log,
            "missing expected top and part in synthesis command")
    # Same monitor and generics, but the reset variant must not identify
    # itself as the earlier v29.12 bitfile. inputs() authenticates these rows.
    manifest = (reports.parent / "inputs.tsv").read_text().splitlines()
    detector, = [row[3] for row in csv.reader(manifest, delimiter="\t")
                 if len(row) == 4 and row[2] == "hdl/recycled_peak.vhd"]
    original = {
        "b0201064e348c72274c450312837409b459dc969c0c1ce44ed59ff8f53bf4646",
        "a50e9549729716844f9f180e43d3d9240605779eef9b9c20bd8eef5f8a386621",  # timing comments
    }
    reset_only = "7fd1a98713d1da65bce9097be6099e285ae84a57b1567739a75a0fd3ff5c1a24"
    buffered = "9340dabf82db282d77a9f056ec6815dbe9ed9754a344d53ca79e70181e115318"
    if detector in original:
        build_id = "1797442437"
    elif detector == reset_only:
        build_id = "1797533579"
    elif detector == buffered and any("hdl/uem_replay_ram.vhd" in row for row in manifest):
        build_id = "1797535645" if any("hdl/uem_cgs.vhd" in row for row in manifest) else "1797535646"
    elif detector == buffered:
        build_id = "1797534747"
    else:
        raise ValueError("unrecognized detector, review diagnostic build ID")
    expected = {"experimental_gate_ack": "1", "use_recycled_v2": "1", "uem_build_id": build_id}
    if any("hdl/uem_replay_ram.vhd" in row for row in manifest):
        expected["use_sample_replay"] = "1"
    for key, value in expected.items():
        actual = set(re.findall(rf"Parameter {key} bound to: (\S+)", log))
        require(actual == {value}, f"{key} expected {value}, found {sorted(actual)}")
    return " ".join(f"{k}={v}" for k, v in expected.items())


def timing(reports):
    text = (reports / "timing.rpt").read_text()
    require(re.search(r"Design State\s*:\s*(Routed|Physopt postRoute|Fully Routed)\s*$", text, re.MULTILINE),
            "timing report is not post-route")
    # Read all twelve fields of the design row, including endpoint counts and TPWS.
    match = re.search(r"\| Design Timing Summary\n[-| \n]+WNS\(ns\).*WHS\(ns\).*WPWS\(ns\).*\n[- ]+\n(.+)", text)
    require(match, "no design timing summary")
    fields = match[1].split()
    require(len(fields) == 12, "incomplete timing summary")
    for i, label in enumerate(("setup", "hold", "pulse width")):
        slack, total, failing, count = fields[4 * i:4 * i + 4]
        require(math.isfinite(float(slack)) and float(slack) >= 0 and float(total) == 0
                and int(failing) == 0 and int(count) > 0,
                f"{label} slack {slack} ns, total {total} ns, {failing}/{count} endpoints failing")
    require("All user specified timing constraints are met." in text, "Vivado did not confirm timing closure")
    coverage = dict(re.findall(r"checking (\w+) \((\d+)\)", text))
    review = ", ".join(f"{key}={coverage[key]}" for key in (
        "no_clock", "unconstrained_internal_endpoints", "no_input_delay", "no_output_delay"))
    return f"WNS {fields[0]}, WHS {fields[4]}, WPWS {fields[8]} ns. Review {review}"


def clocks(reports):
    text = (reports / "clocks.rpt").read_text()
    for name, period in (("fmc228_dclkout0_p", 4), ("clk_out1_gig_ethernet_pcs_pma_0_clk_wiz_0", 8)):
        periods = re.findall(rf"^{name}\s+(\S+)\s+\{{", text, re.MULTILINE)
        require(len(periods) == 1 and float(periods[0]) == period,
                f"{name} expected {period} ns, found {periods}")
    # CDC counts require engineering review, separate from the clock period test.
    cdc = (reports / "cdc.rpt").read_text()
    rows = re.findall(r"^CDC-\d+\s+(Critical|Warning|Info)\s+(\d+)\s", cdc, re.MULTILINE)
    require(rows, "missing CDC report summary")
    critical = sum(int(n) for severity, n in rows if severity == "Critical")
    return f"ADC 4 ns, PCS 8 ns. Review {critical} critical CDC findings"


def route(reports):
    text = (reports / "route.rpt").read_text()

    def count(label):
        values = re.findall(rf"# of {label}\.+\s*:\s*(\d+)\s*:", text)
        require(len(values) == 1, f"expected one count of {label}")
        return int(values[0])

    total = count("routable nets")
    routed = count("fully routed nets")
    errors = count("nets with routing errors")
    summary = f"{routed}/{total} fully routed nets, {errors} routing errors"
    require(total == routed > 0 and errors == 0, summary)
    return summary


def drc(reports):
    text = (reports / "drc.rpt").read_text()
    count = re.search(r"Checks found:\s*(\d+)", text)
    require(count and "Report DRC" in text and "Design State : Fully Routed" in text,
            "missing routed DRC summary")
    counts = re.findall(r"^\|[^|]+\|\s*(Warning|Advisory)\s*\|[^|]+\|\s*(\d+)\s*\|", text, re.MULTILINE)
    bad = re.search(r"^(?:\|[^|]+\||\S+#\d+)\s*(?:Error|Critical Warning)\b.*$", text, re.MULTILINE | re.IGNORECASE)
    if bad:
        raise ValueError(bad[0].strip())
    require(sum(int(n) for _, n in counts) == int(count[1]), "incomplete or unknown DRC severities")
    warnings = sum(int(n) for kind, n in counts if kind == "Warning")
    limit = " (rule limit reached)" if "Report rule limit reached" in text else ""
    return f"0 errors or critical warnings, {warnings} warnings{limit}"


def gt_channels(reports):
    channels = (reports / "gt-channels.txt").read_text().splitlines()
    require(len(channels) == len(set(channels)) == 9 and sum("jesd204_phy" in c for c in channels) == 8
            and sum(c.startswith("pcs_pma/") for c in channels) == 1,
            "expected eight JESD and one PCS/PMA GTX channels")
    return "8 JESD and 1 PCS/PMA GTX channels"


def ip(reports):
    data = json.loads((reports / "ip-comparison.json").read_text())
    require(data["errors"] == [], f"IP audit errors {data['errors']}")
    modes = re.findall(r"^JESD mode (\S+)$", (reports.parent / "build-input.txt").read_text(), re.MULTILINE)
    require(modes in (["native"], ["retained"], ["gtx"]), "missing or conflicting JESD mode")
    inventory = set(audit_ip.COMPONENTS)
    if modes == ["gtx"]:
        inventory.remove(build.JESD)
        inventory.add("uem_gtx_rx")
    require(data["ips"].keys() == inventory, "wrong IP inventory")
    for name, entry in data["ips"].items():
        with (reports / f"{name}.tsv").open(newline="") as stream:
            props = dict(csv.reader(stream, delimiter="\t"))
        require(props["IPDEF"] == entry["to"] and audit_ip.equal(props["IS_LOCKED"], entry["locked"]),
                f"{name} live identity or lock state differs from audit")
        if name == build.JESD and modes == ["retained"]:
            require(entry["retained_dcp_sha256"] == audit_ip.PHY_DCP and entry["to"] == "xilinx.com:ip:jesd204_phy:3.1",
                    "wrong retained JESD identity or DCP")
            continue
        require(entry["release"] == "2025.2" and audit_ip.equal(entry["locked"], "false"),
                f"{name} wrong version or locked")
        if name == "uem_gtx_rx":
            require(entry["to"] == "xilinx.com:ip:gtwizard:3.6" and str(entry["revision"]) == "18",
                    "unexpected GTX Wizard")
        if "fifo" in name:
            require(entry["to"] == "xilinx.com:ip:fifo_generator:13.2", f"{name} unexpected IP version")
            for key, value in RESET_CONFIG.items():
                require(audit_ip.equal(props.get("CONFIG." + key), value), f"{name} expected {key}={value}")
    return f"JESD {modes[0]}, six audited cores, FIFO safety circuits disabled"


ELF = Path("src/sdk/monitor_amc502/monitor_amc502_fmc228.elf")


def monitor(reports):
    build.check_mmi(reports / "monitor.mmi")
    scope = (reports / "monitor-file.rpt").read_text()
    for key, value in {"SCOPED_TO_CELLS": "U0/microblaze_I", "SCOPED_TO_REF": "microblaze_mcs_0",
                       "USED_IN": "implementation", "IS_ENABLED": "1"}.items():
        require(re.search(rf"^{key}\s+\S+\s+\S+\s+{value}\s*$", scope, re.MULTILINE),
                f"expected monitor {key} {value}")
    require(f"/{ELF}\n" in scope, "unexpected scoped ELF")
    return "implementation-scoped monitor ELF, placed 128 KiB little-endian MMI"


def payload(bit):
    # Xilinx .bit has variable-length tagged metadata, including the creation time.
    # Compare the entire e field, including configuration CRC, after reapplying the ELF.
    with bit.open("rb") as f:
        size = bit.stat().st_size

        def take(n):
            require(0 < n <= size - f.tell(), "truncated or empty .bit field")
            return f.read(n)

        take(int.from_bytes(take(2), "big"))
        require(take(2) == b"\0\1", "invalid .bit header")
        for key in b"abcde":
            require(take(1) == bytes([key]), "invalid .bit tag")
            data = take(int.from_bytes(take(4 if key == ord("e") else 2), "big"))
        require(not f.read(1), "trailing .bit data")
        return data


def reapply_monitor(verification, bit, mmi, elf, references):
    vivado = shutil.which(os.environ.get("VIVADO", "vivado"))
    tool = vivado and shutil.which(str(Path(vivado).absolute().with_name("updatemem")))
    tool = tool or shutil.which("updatemem")
    if not tool:
        raise FileNotFoundError("updatemem unavailable")
    require(build.digest(elf) == references[elf.name], "monitor ELF differs from manifest")
    verification.mkdir()
    (verification / "reference.sha256").write_text("".join(f"{sha}  {name}\n" for name, sha in references.items()))
    result = verification / "reapplied.bit"
    with (verification / "command.log").open("w") as log:
        subprocess.run([str(Path(tool).absolute()), "-meminfo", mmi, "-data", elf,
                        "-proc", "mcs_imp/U0/microblaze_I", "-bit", bit, "-out", result], cwd=verification,
                       stdout=log, stderr=subprocess.STDOUT, timeout=300, check=True)
    require(result.is_file() and (verification / "updatemem.log").is_file(),
            "updatemem did not generate a new bitfile and log")
    a, b = payload(bit), payload(result)
    require(a == b, "monitor reapplication changed the configuration payload")
    (verification / "compare.log").write_text(
        f"{len(a)} configuration bytes, SHA-256 {hashlib.sha256(a).hexdigest()}\n" * 2
        + "Configuration payloads match byte for byte.\n")


def monitor_payload(reports, reapply):
    out = reports.parent
    bit = bitfile(out)
    mmi = reports / "monitor.mmi"
    elf = out / ELF
    _, _, rel, sha = next(row for row in build.rows() if row[0] == "elf")
    require(Path("src") / rel == ELF, "unexpected monitor selection")
    references = {bit.name: build.digest(bit), mmi.name: build.digest(mmi), elf.name: sha}
    verification = out / "verification"
    if reapply:
        reapply_monitor(verification, bit, mmi, elf, references)
    elif out.name == "inputs" and not verification.exists():
        verification = out.parent / "verification"
    rows = (verification / "reference.sha256").read_text().splitlines()
    actual = {Path(name).name: digest for digest, name in (line.split(None, 1) for line in rows)}
    require(len(rows) == 3 and actual == references,
            "monitor evidence does not match the bitstream, MMI and pinned ELF")
    log = (verification / "updatemem.log").read_text()
    require("updatemem v2025.2 " in log and "update_mem completed successfully" in log,
            "no successful updatemem 2025.2 evidence")
    data = payload(bit)
    line = f"{len(data)} configuration bytes, SHA-256 {hashlib.sha256(data).hexdigest()}"
    require((verification / "compare.log").read_text().splitlines()
            == [line, line, "Configuration payloads match byte for byte."], "monitor payload comparison mismatch")
    return f"updatemem 2025.2 matched {len(data)} configuration bytes"


def check_reports(directory: Path, *, reapply=False) -> dict[str, tuple[str, str]]:
    """Read build.py output or a delivered archive. Only reapply on a fresh local build."""
    out = directory.resolve()
    if not reapply and (out / "delivered/inputs").is_dir():
        out = out / "delivered/inputs"
    reports = out / "reports"
    checks = {fn.__name__: fn for fn in (synthesis, timing, clocks, route, drc, gt_channels, ip, monitor)}
    checks["monitor_payload"] = lambda path: monitor_payload(path, reapply)
    results = {}
    for name, fn in checks.items():
        try:
            results[name] = ("PASS", fn(reports))
        except FileNotFoundError as exc:
            results[name] = ("UNAVAILABLE", str(exc))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration, csv.Error,
                ET.ParseError, subprocess.SubprocessError) as exc:
            results[name] = ("FAIL", str(exc) or type(exc).__name__)
    return results
