#!/usr/bin/env python3
"""Exercise short-area latching at the production sumarea FIFO write interface."""
import argparse
from bisect import bisect_right
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
from typing import NamedTuple, Union

HERE = Path(__file__).resolve().parent
SLOT = 80
START = 32
GATE = 12
PEDESTAL = (32, 32, 32, 32)
RELEASE = (-160, -144, -192, -176)

# Each row is one 4 ns group, lane 0 first. The mixed leading groups influence
# the existing height detector without opening an area. The threshold is -500.
short4 = {
    30: (-1360, 0, -1184, -1168), 31: (-1792, 0, -1792, -2256),
    32: (-2144, -1952, -1632, -2176), 33: RELEASE,
}
short8 = {
    30: (-2480, 0, -1472, -1984), 31: (-2656, -2688, -1072, 0),
    32: (-2384, -1632, -1776, -1648), 33: (-2000, -688, -928, -656), 34: RELEASE,
}
short8_at_release = {
    31: (-1760, 0, -1632, -496), 32: (-2112, -944, -1760, -1744),
    33: (-1472, -1600, -896, -1888), 34: RELEASE,
}
# This is the established 25-sample triangle, moved later within its own gate.
long_pulse = {}
for offset in range(25):
    tick, lane = divmod(offset, 4)
    long_pulse.setdefault(40 + tick, list(PEDESTAL))[lane] = -10000 - (12 - abs(12 - offset)) * 500

CASES = {
    "short4_release": short4,
    "long_control": long_pulse,
    "short8_before_release": short8,
    "short4_after_long": short4,
    "short8_release": short8_at_release,
    "late4": {32: (-640, -768, -1024, -896), 33: RELEASE},
    "late8": {32: (-640, -768, -1024, -896), 33: (-640, -768, -896, -1024), 34: RELEASE},
    "threshold_equality": {32: (-500, -500, -500, -500)},
    "three_below": {32: (-768, -1024, -768, -496)},
    "closed_gate": short4,
}


class Witness(NamedTuple):
    groups: dict
    gate: Union[range, frozenset]
    resets: tuple = tuple(range(8))


def translated(samples, phase, start=40):
    groups = {}
    for i, value in enumerate(samples, start=4 * start + phase):
        tick, lane = divmod(i, 4)
        groups.setdefault(tick, list(PEDESTAL))[lane] = value
    return groups


def candidate_witnesses():
    ordinary_gate = range(GATE, 70)
    result = {}
    pair = [-608 - 32 * min(i, 23 - i) for i in range(24)]
    for label, first, second in (("deeper_later", 1, 2), ("deeper_first", 2, 1), ("equal_minima", 1, 1)):
        pulse = [first * value for value in pair] + [second * value for value in pair]
        for phase in range(4):
            result[f"{label}_{phase}"] = Witness(translated(pulse, phase), ordinary_gate)

    for width in range(3, 8):
        for phase in range(4):
            # Equality brackets the interval without qualifying its mixed entrance group.
            pulse = [-500, *[-960 + 16 * abs(2 * i - width + 1) for i in range(width)], -500]
            result[f"below_{width}_phase_{phase}"] = Witness(translated(pulse, phase - 1, 32), ordinary_gate)

    for label, index in (("entry_equality", 32), ("release_equality", 33)):
        groups = dict(short4)
        groups[index] = (-500, *groups[index][1:])
        result[label] = Witness(groups, ordinary_gate)

    for end in (42, 43, 44, 48, 65):
        result[f"gate_low_{end}"] = Witness(long_pulse, range(GATE, end))

    for lane, order in ((1, (1, 0, 2, 3)), (2, (1, 2, 0, 3))):
        groups = {tick: [group[i] for i in order] for tick, group in short4.items()}
        result[f"height_lane_{lane}"] = Witness(groups, ordinary_gate)

    groups = {**short4, 32: (-2143, *short4[32][1:]), 33: (-157, *short4[33][1:])}
    result["transport_tail_bits"] = Witness(groups, ordinary_gate)
    groups = {**long_pulse, **{tick + 28: group for tick, group in short4.items()}}
    result["same_gate_after_wide"] = Witness(groups, range(GATE, 78))

    lead = {38: (-768, 32, 32, 32), 39: (-1024, 32, 32, 32)}
    rail = (-32768,) * 4
    result["rail_preview"] = Witness({**lead, **{tick: rail for tick in range(40, 52)}}, ordinary_gate)
    result["rail_exact_i32_min"] = Witness({**lead, **{tick: rail for tick in range(40, 40 + 16384)}},
                                             range(GATE, 40 + 16384 + 2))
    mixed = (-768, 32767, 32767, 32767)
    result["signed_mixed"] = Witness({**long_pulse, **{tick: mixed for tick in range(47, 64)}}, ordinary_gate)

    groups = {**short4, **{tick + SLOT: group for tick, group in short4.items()}}
    gates = frozenset(range(GATE, 65)) | frozenset(range(GATE + SLOT, 65 + SLOT))
    result["reset_pending"] = Witness(groups, gates, (*range(8), *range(39, 44)))

    return result


# Exact v29.4 height evaluations of the same synthetic samples. These fixtures
# also preserve current absences, including the narrow quartets recognized too late.
WIDE_HEIGHT = [(47, 0x700000220000CF2C)]
RAIL_HEIGHT = [(45, 0x4000002000008000)]
EXTENDED_HEIGHTS = {
    "deeper_later_0": [(47, 0x700000220000FD20), (53, 0x700000280000FA40)],
    "deeper_later_1": [(47, 0x700000220000FD00), (53, 0x700000280000FA00)],
    "deeper_later_2": [(48, 0x700000230000FD60), (54, 0x700000290000FAC0)],
    "deeper_later_3": [(48, 0x700000230000FD40), (54, 0x700000290000FA80)],
    "deeper_first_0": [(47, 0x700000220000FA40), (53, 0x700000280000FD20)],
    "deeper_first_1": [(47, 0x700000220000FA00)],
    "deeper_first_2": [(48, 0x700000230000FAC0), (54, 0x700000290000FD60)],
    "deeper_first_3": [(48, 0x700000230000FA80), (54, 0x700000290000FD40)],
    "equal_minima_0": [(47, 0x700000220000FD20), (53, 0x700000280000FD20)],
    "equal_minima_1": [(47, 0x700000220000FD00)],
    "equal_minima_2": [(48, 0x700000230000FD60), (54, 0x700000290000FD60)],
    "equal_minima_3": [(48, 0x700000230000FD40), (54, 0x700000290000FD40)],
    "below_7_phase_1": [(38, 0x7000001900000020)],
    "entry_equality": [],
    "release_equality": [(36, 0x400000170000FE0C)],
    "gate_low_42": [],
    "gate_low_43": [],
    "gate_low_44": WIDE_HEIGHT,
    "gate_low_48": WIDE_HEIGHT,
    "gate_low_65": WIDE_HEIGHT,
    "height_lane_1": [(36, 0x500000170000FF60)],
    "height_lane_2": [(36, 0x600000170000FF60)],
    "transport_tail_bits": [(36, 0x400000170000FF63)],
    "same_gate_after_wide": [*WIDE_HEIGHT, (64, 0x400000330000FF60)],
    "rail_preview": RAIL_HEIGHT,
    "rail_exact_i32_min": RAIL_HEIGHT,
    "signed_mixed": WIDE_HEIGHT,
}


def write_stimulus(out):
    with (out / "stimulus.txt").open("w") as stream:
        for index, (name, groups) in enumerate(CASES.items()):
            for tick in range(SLOT):
                reset = index == 0 and tick < 8
                gate = name != "closed_gate" and GATE <= tick < 65
                print(int(reset), int(gate), *groups.get(tick, PEDESTAL), file=stream)


def write_witnesses(out, witnesses):
    starts = {}
    start = 0
    with (out / "stimulus.txt").open("w") as stream:
        for name, case in witnesses.items():
            starts[name] = start
            end = max(max(case.groups, default=0), max(case.gate, default=0), max(case.resets, default=0)) + 20
            for tick in range(end):
                print(int(tick in case.resets), int(tick in case.gate), *case.groups.get(tick, PEDESTAL), file=stream)
            start += end
    return starts


def simulate(tool, hdl, out):
    tb = HERE / "short_area_tb.vhd"
    if tool == "ghdl":
        ghdl = os.environ.get("GHDL", "ghdl")
        commands = [
            [ghdl, "--version"],
            [ghdl, "-a", "--std=93", "--work=common", hdl / "TextUtil.vhd"],
            [ghdl, "-a", "--std=93", hdl / "sumarea_module.vhd", tb],
            [ghdl, "--elab-run", "--std=93", "short_area_tb", "--assert-level=error"],
        ]
    elif tool == "nvc":
        nvc = os.environ.get("NVC", "nvc")
        flags = [nvc, "--std=1993", "-L", "."]
        commands = [
            [nvc, "--version"],
            [*flags, "--work=common", "-a", hdl / "TextUtil.vhd"],
            [*flags, "-a", hdl / "sumarea_module.vhd", tb],
            [*flags, "-e", "short_area_tb", "-r", "--exit-severity=error", "short_area_tb"],
        ]
    else:
        commands = [
            ["xvhdl", "--version"],
            ["xvhdl", "--work", "common", hdl / "TextUtil.vhd"],
            ["xvhdl", "--work", "work", hdl / "sumarea_module.vhd", tb],
            ["xelab", "work.short_area_tb", "-s", "short_area"],
            ["xsim", "short_area", "-runall"],
        ]
    with (out / "sim.log").open("w") as stream:
        for cmd in commands:
            print("$", *cmd, file=stream, flush=True)
            subprocess.run(cmd, cwd=out, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=150)
    log = (out / "sim.log").read_text()
    if "SHORT_AREA_COMPLETE" not in log or any(line.startswith(("Failure:", "Error:", "Fatal:")) for line in log.splitlines()):
        raise ValueError("simulation failed or did not complete")


def read_trace(out, starts=None):
    if starts is None:
        starts = {name: index * SLOT for index, name in enumerate(CASES)}
    events = {name: [] for name in starts}
    offsets = list(starts.values())
    names = list(starts)
    with (out / "trace.csv").open() as stream:
        for row in csv.DictReader(stream):
            cycle = int(row["cycle"])
            case_no = bisect_right(offsets, cycle) - 1
            tick = cycle - offsets[case_no]
            events[names[case_no]].append((tick, row["kind"], int(row["word"], 16)))
    return events


def signed_height(word):
    return ((word & 0xffff) ^ 0x8000) - 0x8000


def height_tick(word):
    return (word >> 32) & 0xfffffff


def area_words(case, heights):
    """Calculate expected frames from signed stimulus groups and frozen height writes."""
    wire_offset = 2 - case.gate.start
    words = []
    tick = case.gate.start + 3
    # The legacy FSM may finish an admitted area after inwr deasserts.
    while tick + 3 < case.gate.stop:
        if not all(value < -500 for value in case.groups.get(tick, PEDESTAL)):
            tick += 1
            continue
        begin = tick
        tick += 1
        while not all(value > -500 for value in case.groups.get(tick, PEDESTAL)):
            tick += 1
        release = tick
        candidates = [word for _, word in heights if begin + wire_offset <= height_tick(word) <= release + wire_offset]
        if not candidates:
            continue
        selected = min(candidates, key=lambda word: (signed_height(word), height_tick(word)))
        maximum = height_tick(selected) - wire_offset
        assert begin <= maximum <= release
        subtotals = [sum(case.groups.get(i, PEDESTAL)) for i in range(begin, release)]
        full = sum(subtotals)
        partial = sum(subtotals[:maximum - begin + 1])
        assert -(1 << 31) <= full < 1 << 31
        assert -(1 << 31) <= partial < 1 << 31
        words.extend([0x11110000 | (selected & 0xffff), full & 0xffffffff, partial & 0xffffffff,
                      height_tick(selected), begin + wire_offset, release + wire_offset])
    return words


def check_candidate(case, rows, heights):
    observed_heights = [(tick, word) for tick, kind, word in rows if kind == "height"]
    if observed_heights != heights:
        raise AssertionError(f"height writes expected {heights!r}, observed {observed_heights!r}")
    for _, word in observed_heights:
        group = height_tick(word) + case.gate.start - 2
        lane = (word >> 60) & 3
        expected = case.groups.get(group, PEDESTAL)[lane]
        if signed_height(word) != expected:
            raise AssertionError(f"height {word:016X} disagrees with stimulus group {group}, lane {lane}: {expected}")
    expected_area = area_words(case, heights)
    observed_area = [(tick, word) for tick, kind, word in rows if kind == "area"]
    if [word for _, word in observed_area] != expected_area:
        expected = [f"{word:08X}" for word in expected_area]
        observed = [f"{word:08X}" for _, word in observed_area]
        raise AssertionError(f"area words expected {expected!r}, observed {observed!r}")
    for start in range(0, len(observed_area), 6):
        first_tick = observed_area[start][0]
        if [tick for tick, _ in observed_area[start:start + 6]] != list(range(first_tick, first_tick + 6)):
            raise AssertionError(f"nonconsecutive area writes: {observed_area[start:start + 6]!r}")


def expected_rows(name, legacy):
    # (write tick, full 64-bit word) from the pre-fix height stream.
    heights = {
        "short4_release": (36, 0x400000170000FF60),
        "short4_after_long": (36, 0x400000170000FF60),
        "short8_before_release": (36, 0x400000170000F830),
        "short8_release": (37, 0x400000180000FF60),
        "long_control": (47, 0x700000220000CF2C),
    }
    if name not in heights:
        return []
    tick, height = heights[name]
    rows = [(tick, "height", height)]
    if name == "long_control":
        first_write = 52
        words = [0x1111CF2C, 0xFFFBED88, 0xFFFDAAD8, 35, 30, 37]
    else:
        samples = CASES[name]
        release = max(samples)
        # 22 is the recorded begin for a group at tick 32 with gate opening at 12.
        begin = START - GATE + 2
        end = begin + release - START
        tmax = (height >> 32) & 0x0fffffff
        past_peak = min(release, START + tmax - begin + 1)
        full = sum(sum(samples[t]) for t in range(START, release))
        partial = sum(sum(samples[t]) for t in range(START, past_peak))
        if legacy:
            # Cold initialization reports 1; later trials inherit 35 from the control.
            full = partial = 0
            tmax = 1 if name == "short4_release" else 35
        first_write = release + 5
        words = [0x11110000 | (height & 0xffff), full & 0xffffffff,
                 partial & 0xffffffff, tmax, begin, end]
    return rows + [(first_write + i, "area", word) for i, word in enumerate(words)]


def check_reset(rows):
    first_frame_prefix = [(36, "height", 0x400000170000FF60), (38, "area", 0x1111FF60)]
    first = [row for row in rows if row[0] < SLOT]
    if first != first_frame_prefix:
        raise AssertionError(f"reset left writes after the first word: {first!r}")
    second = [(tick - SLOT, kind, word) for tick, kind, word in rows if tick >= SLOT]
    check_candidate(Witness(short4, range(GATE, 65)), second, [(36, 0x400000170000FF60)])


def record_result(results, failures, name, rows, error):
    record = {"status": "PASS" if error is None else "FAIL"}
    area = [word for _, kind, word in rows if kind == "area"]
    if len(area) == 6:
        record["area_words"] = [f"{word:08X}" for word in area]
        record["width_ns"] = (area[5] - area[4]) * 4
        record["max_ns"] = area[3] * 4
    if error is not None:
        failures.append(name)
        record.update(error=str(error), observed=rows)
    results["cases"][name] = record
    if error is None:
        print(name, record["status"])
    else:
        print(name, record["status"], error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("simulator", choices=["ghdl", "nvc", "xsim"])
    parser.add_argument("hdl", type=Path, help="directory containing TextUtil.vhd and sumarea_module.vhd")
    parser.add_argument("output", type=Path, help="fresh output directory")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--legacy", action="store_true", help="verify the original peak-area defect")
    modes.add_argument("--experimental", action="store_true", help="verify the d219691 early-release experiment")
    args = parser.parse_args()
    out, hdl = args.output.resolve(), args.hdl.resolve()
    out.mkdir(parents=True, exist_ok=False)
    write_stimulus(out)
    simulate(args.simulator, hdl, out)
    events = read_trace(out)
    digests = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in (hdl / "sumarea_module.vhd", hdl / "TextUtil.vhd",
                         HERE / "short_area_tb.vhd", Path(__file__), out / "stimulus.txt", out / "trace.csv")}
    mode = "legacy" if args.legacy else "experimental" if args.experimental else "candidate"
    results = {"simulator": args.simulator, "mode": mode, "sha256": digests, "cases": {}}
    failures = []
    for name, rows in events.items():
        want = expected_rows(name, args.legacy)
        error = None
        try:
            if mode == "candidate":
                gate = range(GATE, 65 if name != "closed_gate" else GATE)
                heights = [(tick, word) for tick, kind, word in want if kind == "height"]
                check_candidate(Witness(CASES[name], gate), rows, heights)
            elif rows != want:
                raise AssertionError(f"expected {want!r}, observed {rows!r}")
        except AssertionError as failure:
            error = failure
        record_result(results, failures, name, rows, error)

    if mode == "candidate":
        expanded = out / "expanded"
        expanded.mkdir()
        witnesses = candidate_witnesses()
        starts = write_witnesses(expanded, witnesses)
        simulate(args.simulator, hdl, expanded)
        for path in (expanded / "stimulus.txt", expanded / "trace.csv"):
            digests[str(path.relative_to(out))] = hashlib.sha256(path.read_bytes()).hexdigest()
        for name, rows in read_trace(expanded, starts).items():
            error = None
            try:
                if name == "reset_pending":
                    check_reset(rows)
                else:
                    heights = EXTENDED_HEIGHTS.get(name, []) if name.startswith("below_") else EXTENDED_HEIGHTS[name]
                    check_candidate(witnesses[name], rows, heights)
            except AssertionError as failure:
                error = failure
            record_result(results, failures, name, rows, error)

    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    if failures:
        raise SystemExit("mismatched FIFO writes: " + ", ".join(failures))


if __name__ == "__main__":
    main()
