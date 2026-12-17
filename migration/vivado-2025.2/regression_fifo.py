"""Check PG057 v13.2 pp.127–131 against observed FIFO pins, in picoseconds."""
import csv
import os
import re
import shutil
import subprocess

import audit_ip
import build

SLOW = 8000  # actual 250 MHz JESD write and 125 MHz GMII read clocks
MINIMUM = SLOW
RECOMMENDED = max(3, 2) * SLOW
GAP = 6 * SLOW
GUARD = 30 * SLOW  # Figure 3-30, without safety circuit
RESET_CONFIG = {
    "INTERFACE_TYPE": "Native", "Fifo_Implementation": "Independent_Clocks_Block_RAM",
    "Performance_Options": "Standard_FIFO", "Reset_Pin": "true", "Reset_Type": "Asynchronous_Reset",
    "Enable_Reset_Synchronization": "true", "synchronization_stages": "2",
    "Full_Flags_Reset_Value": "1", "Enable_Safety_Circuit": "false",
}
PINS = {f":link_tb:fmc:pf_{ch}_imp:{instance}:rst" for ch in range(4) for instance in (
    "peakhighfifo_imp", "recycled_detector:areas:banks(0):storage",
    "recycled_detector:areas:banks(1):storage")}


def configuration():
    # This contract is specific to the one core used for heights AND both
    # area banks. XCI 'clock frequency' defaults do not drive its pins.
    ref, params, _ = audit_ip.legacy(build.SRC / "ip/peakhigh_fifo/peakhigh_fifo.xci")
    if ref != "xilinx.com:ip:fifo_generator:13.1" or not RESET_CONFIG.items() <= params.items():
        raise ValueError("peakhigh_fifo reset configuration changed, review PG057 contract")
    return "native independent-clock BRAM, async, sync stages 2, FULL reset 1, safety off"


def violations(row):
    errors = []
    if row["width"] < MINIMUM or not row["wr_edges"] or not row["rd_edges"]:
        errors.append("width")
    if row["gap"] is not None and row["gap"] < GAP:
        errors.append("gap")
    for op in ("write", "read"):
        if row[op] is not None and row[op] < GUARD:
            errors.append(op)
    if row["blocked"]:
        errors.append("full")
    return errors


def pulses(log, control=False, recovery=False):
    rows, last = [], {}
    gate = 0
    marker = "RESET_CASE " if recovery else "GATE_START "
    run = log.stem if recovery else log.parent.name
    for line in log.read_text().splitlines():
        if marker in line:
            number = int(line.split(marker)[1].split()[0])
            if number != gate + 1:
                raise ValueError(f"missing gate marker in {log}")
            gate = number
        if "FIFO_PIN " not in line:
            continue
        pin, ps, op, *args = line.split("FIFO_PIN ")[1].split()
        time = int(ps)
        prev = last.get(pin)
        if op == "assert":
            gap = time - prev["release"] if prev else None
            last[pin] = {"run": run, "gate": gate, "pin": pin, "start": time, "gap": gap,
                         "write": None, "read": None, "blocked": False}
            rows.append(last[pin])
        elif not prev:
            raise ValueError(f"{op} before first reset on {pin}")
        elif op == "release" and "release" not in prev:
            prev["release"] = time
            prev["width"] = time - prev["start"]
            prev["wr_edges"], prev["rd_edges"] = map(int, args)
        elif op in ("write", "read") and prev[op] is None:
            prev[op] = time
        elif op == "write_blocked":
            prev["blocked"] = True
        else:
            raise ValueError(f"unexpected pin observation {line}")
    count = 4 if recovery else 5
    pins = {p.replace(":link_tb:fmc:", ":reader_tb:dut:") for p in PINS} if recovery else PINS
    if not control and (gate + 1 != count or len(rows) != count * len(pins)
                        or any({r["pin"] for r in rows if r["gate"] == g} != pins for g in range(count))):
        raise ValueError(f"expected {count} resets on each of 12 FIFOs in {log}")
    for row in rows:
        if "release" not in row:
            raise ValueError(f"unfinished reset on {row['pin']} in {log}")
        for op in ("read", "write"):
            if row[op] is not None:
                row[op] -= row["release"]
        row["violations"] = ",".join(violations(row))
    return rows


def controls(out):
    ghdl = os.environ.get("GHDL", "ghdl")
    if not shutil.which(ghdl):
        return "UNAVAILABLE", "GHDL required for pin controls"
    work = out / "fifo-controls"
    work.mkdir()
    tests = build.ROOT / "tests"
    log = work / "controls.log"
    with log.open("w") as stream:
        for command in (
            [ghdl, "-a", "--std=08", tests / "sim_udp/fifo_models.vhd",
             tests / "sim_link/fifo_observer.vhd", tests / "sim_link/fifo_controls_tb.vhd"],
            [ghdl, "-r", "--std=08", "fifo_controls_tb", "--assert-level=error"],
        ):
            subprocess.run(command, cwd=work, check=True, stdout=stream, stderr=subprocess.STDOUT, timeout=60)
    observed = [(r["width"], r["violations"]) for r in pulses(log, control=True)]
    if observed != [(4000, "width"), (8000, ""), (24000, ""), (256000, ""), (24000, "write,read")]:
        raise ValueError(f"unexpected FIFO controls {observed}")
    return "PASS", "rejected 4 ns and early write/read, accepted 8/24/256 ns with 240 ns recovery"


def save_rows(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def recovery(out):
    # Reset 2 interrupts the first packet. Reset 3 is the first sample
    # after rearming. Time the actual pin gap, independent of bus latency.
    rows, results = [], {}
    for delay in (20, 200):
        subset = []
        for phase in range(500, 8000, 1000):
            subset.extend(pulses(out / "recovery" / f"{delay}-{phase}.log", recovery=True))
        rows.extend(subset)
        gaps = [r["gap"] for r in subset if r["gate"] == 3]
        bad = sum(g < GAP for g in gaps)
        results[f"csr_gap_{delay}ns"] = (
            "FAIL" if bad else "PASS",
            f"{bad}/{len(gaps)} gaps below 48 ns, range {min(gaps)/1000:g} to {max(gaps)/1000:g} ns")
    save_rows(out / "recovery-pins.tsv", rows)
    for gate, name in enumerate(("startup", "ordinary", "clear", "rearm")):
        results["csr_" + name] = width_summary([r for r in rows if r["gate"] == gate])
    if any(r["blocked"] or r["write"] is not None or (r["gate"] != 3 and "gap" in violations(r))
           for r in rows):
        results["csr_sequence"] = ("FAIL", "unexpected write or short gap before recovery")
    results["csr_read"] = access_summary(rows, "read")
    return results


def width_summary(rows):
    bad = sum("width" in violations(r) for r in rows)
    missed = sum(r["rd_edges"] == 0 for r in rows)
    short = sum(r["width"] < RECOMMENDED for r in rows)
    widths = ", ".join(f"{w / 1000:g}" for w in sorted({r["width"] for r in rows}))
    detail = (f"{widths} ns, {bad}/{len(rows)} below minimum or missing edges, "
              f"{missed} with no read edge, {short} below recommended 24 ns")
    return "FAIL" if bad else "PASS", detail


def access_summary(rows, op):
    first = min((r for r in rows if r[op] is not None), key=lambda r: r[op])
    bad = sum(op in violations(r) for r in rows)
    detail = (f"{bad} enables inside 240 ns guard, earliest {first[op] / 1000:g} ns after release "
              f"({first['run']} gate {first['gate']}, {first['pin']})")
    return "FAIL" if bad else "PASS", detail


def summarize(out, full):
    phases = range(500, 8000, 1000) if full else (500, 4500)
    rows = []
    for mode in ("phase", "raw4"):
        for phase in phases:
            run = out / "link" / f"{mode}-{phase}"
            observed = pulses(run / "sim.log")
            if mode == "raw4":
                for op in ("read", "write"):
                    if {r["pin"] for r in observed if r["gate"] == 1 and r[op] is not None} != PINS:
                        raise ValueError(f"{run.name} missing {op} coverage on long gate")
            rows.extend(observed)
    save_rows(out / "fifo-pins.tsv", rows)

    def group(r):
        if not r["gate"]:
            return "startup"
        if r["run"].startswith("raw4-") and r["gate"] == 3:
            return "zero"
        return "ordinary" if r["gate"] == 1 else "rearm"

    results = {}
    for name in ("startup", "ordinary", "zero", "rearm"):
        results["fifo_" + name] = width_summary([r for r in rows if group(r) == name])
    gap = min(r["gap"] for r in rows if r["gap"] is not None)
    results["fifo_gap"] = ("FAIL" if gap < GAP else "PASS", f"shortest gap {gap / 1000:g} ns (minimum 48 ns)")
    for op in ("write", "read"):
        results["fifo_" + op] = access_summary(rows, op)
    blocked = sum(r["blocked"] for r in rows)
    results["fifo_full"] = ("FAIL" if blocked else "PASS", f"{blocked} resets followed by writes while model FULL")
    return results


# Detector timing is measured at the producer, before FULL can mask a hit.
# The two lists give height_valid and area_valid offsets in ADC clocks from
# the first quartet. Guard these independently of the FIFO pin timing.
BOUNDARY = {
    "early-48": ([], []),  # opening at sample 56 cannot include sample 48
    "early-49": ([22], [28]),
    "early-50": ([22], [28]),
    "early-51": ([22], [28]),
    "early-52": ([23], [28]),
    "both-banks": ([22, 33], [33, 37]),
    "quiet-rearm": ([], []),
}
ADC = 4000


def overlap_trace(log, minimum, rearm_ticks=0):
    events = re.findall(r"\b(GATE_START|HEIGHT_VALID|AREA_VALID) (\d+) (\d+)", log.read_text())
    rows = pulses(log, control=True)
    delay = 0
    if rearm_ticks:
        # Each rearm case has an eight-tick clear on all three FIFOs,
        # then a first sample before the next legal FIFO assertion.
        if len(rows) != 6 * len(BOUNDARY):
            raise ValueError(f"{log.name}: incomplete rearm coverage")
        clears = [r for i, r in enumerate(rows) if i % 6 < 3]
        rows = [r for i, r in enumerate(rows) if i % 6 >= 3]
        if any(r["width"] != 8 * ADC or "width" in violations(r) for r in clears):
            raise ValueError(f"{log.name}: missing recovery clear")
        if any(r["gap"] != GAP for r in rows):
            raise ValueError(f"{log.name}: expected 48 ns from release to deferred reset")
        delay = GAP - rearm_ticks * ADC
    if len(rows) != 3 * len(BOUNDARY):
        raise ValueError(f"{log.name}: incomplete FIFO reset coverage")
    for gate, (case, (heights, areas)) in enumerate(BOUNDARY.items(), 1):
        group = [r for r in rows if r["gate"] == gate]
        label = f"{log.name} {case}"
        if len(group) != 3:
            raise ValueError(f"{label}: expected one reset per FIFO")
        start = group[0]["start"] - delay
        expected = {"GATE_START": [0], "HEIGHT_VALID": heights, "AREA_VALID": areas}
        for event, ticks in expected.items():
            observed = [int(t) - start for name, n, t in events if name == event and int(n) == gate]
            if observed != [tick * ADC for tick in ticks]:
                raise ValueError(f"{label}: {event} at {observed} ps, expected ticks {ticks}")
        # Area serialization takes one additional cycle to present the first
        # beat. A second independent area must exercise the alternate bank.
        writes = {"peakhighfifo_imp": heights[:1],
                  "banks(0)": [t + 1 for t in areas[:1]],
                  "banks(1)": [t + 1 for t in areas[1:]]}
        for part, ticks in writes.items():
            pins = [r for r in group if part in r["pin"]]
            if len(pins) != 1:
                raise ValueError(f"{label}: expected exactly one {part}")
            row = pins[0]
            row.update(run=log.stem, case=case, first_sample=start)
            if (row["start"] != start + delay or row["width"] != group[0]["width"]
                    or row["width"] < minimum or "width" in violations(row)):
                raise ValueError(f"{label}: wrong reset at {part}")
            write = None if row["write"] is None else row["write"] + row["width"] + delay
            if write != (ticks[0] * ADC if ticks else None) or row["blocked"]:
                raise ValueError(f"{label}: {part} unexpected or blocked first write at {write} ps")
    return rows


def overlap(out):
    directory = out / "overlap"
    if (directory / "cases.txt").read_text().splitlines() != list(BOUNDARY):
        raise ValueError("wrong overlap cases or order")
    native, trial, rearmed = [], [], []
    for phase in range(500, 8000, 1000):
        actual = overlap_trace(directory / f"{phase}-0.log", RECOMMENDED)
        extended = overlap_trace(directory / f"{phase}-{RECOMMENDED // 1000}.log", RECOMMENDED)
        for a, b in zip(actual, extended, strict=True):
            if (a["gate"], a["pin"], a["start"], max(a["width"], RECOMMENDED)) != (
                    b["gate"], b["pin"], b["start"], b["width"]):
                raise ValueError(f"overlap changed gate timing or reset at {a['run']} gate {a['gate']}")
        native.extend(actual)
        trial.extend(extended)
        for gap in (9, 1):
            rearmed.extend(overlap_trace(directory / f"{phase}-rearm-{gap}.log", RECOMMENDED, gap))
    save_rows(out / "overlap-pins.tsv", native + trial + rearmed)
    first = min(r["write"] for r in trial if r["write"] is not None)
    rapid = min(r["write"] for r in rearmed if r["write"] is not None)
    # Preserve the measured lead time, independently of the vendor limits.
    floor = 22 * ADC - RECOMMENDED
    return {
        "overlap_timing": ("PASS" if first >= floor else "FAIL",
                           ("8 phases, first height 88 ns, area 112 ns, area write 116 ns. "
                           f"Trial reset >=24 ns, modeled FULL 20 ns, {first/1000:g} ns to first enable "
                           f"after release (floor {floor/1000:g} ns)")),
        "overlap_rearm": ("PASS" if rapid >= 5 * ADC else "FAIL",
                          f"4/36 ns clear-to-sample spacing, shortest release-to-write {rapid/1000:g} ns"),
        # Score only real RTL enables against the existing access policy.
        # The reader's request time here is synthetic. FMC read timing is
        # checked separately by sim_link and sim_recovery.
        "overlap_write": access_summary(native + rearmed, "write"),
    }
