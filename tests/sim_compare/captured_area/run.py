#!/usr/bin/env python3
"""Replay v29.4 bench captures through production sumarea_module in GHDL."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FLAGS = ("--std=08", "-fsynopsys")
TICK_MASK = (1 << 28) - 1
SIGNED_PADDING = (32767,) * 4


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(ghdl, work, *args):
    result = subprocess.run([ghdl, *args], check=False, cwd=work, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=60)
    if result.returncode:
        raise RuntimeError(f"GHDL exit {result.returncode}\n{result.stdout}")
    return result.stdout


def read_groups(fixture):
    path = HERE / fixture["groups"]
    assert sha256(path) == fixture["groups_sha256"], f"Changed captured samples in {path.name}"
    assert fixture["first_tick"] == 0, "These vectors start at the gate origin"
    groups = [tuple(map(int, line.split())) for line in path.read_text().splitlines()]
    assert len(groups) == 512
    assert all(len(group) == 4 and all(-32768 <= sample <= 32767 for sample in group) for group in groups)
    return groups


def write_stimulus(path, groups, gate_ticks):
    # The test observes the recorded regions within the captured input.
    assert len(groups) + 32 < gate_ticks
    with path.open("w") as stream:
        for cycle in range(16):
            print(int(cycle < 8), 0, *SIGNED_PADDING, file=stream)
        for group in groups + [SIGNED_PADDING] * 32:
            print(0, 1, *group, file=stream)
        for _ in range(32):
            print(0, 0, *SIGNED_PADDING, file=stream)


def read_records(trace):
    assert "simulation finished" in trace, "GHDL did not reach bench completion"
    heights, areas, frame = [], [], []
    last_cycle = None
    line_pattern = r"\(report note\): ([HA]) (\d+) ([0-9A-Z-]+)$"
    for kind, cycle, value in re.findall(line_pattern, trace, re.MULTILINE):
        word = int(value, 16)
        if kind == "H":
            assert word >> 62 == 1 and word & 0xffff0000 == 0, f"Invalid height word {value}"
            heights.append((word >> 32, word & 0xffffffff))
        else:
            cycle = int(cycle)
            if frame:
                assert cycle == last_cycle + 1, "Gap in six-word area frame"
            frame.append(word)
            last_cycle = cycle
            if len(frame) == 6:
                assert frame[0] >> 16 == 0x1111 and all(tick <= TICK_MASK for tick in frame[3:]), frame
                areas.append(tuple(frame))
                frame.clear()
    assert not frame, "Incomplete six-word area frame"
    return heights, areas


def height_tick(height):
    return height[0] & TICK_MASK


def signed_height(height):
    return (height[1] ^ 0x8000) - 0x8000


def expected_fixed_areas(wire_areas, wire_heights, groups, threshold):
    result = []
    for _, _, _, _, begin, end in wire_areas:
        # Stored begin and end are shifted by two ticks from raw group zero.
        first, release = begin - 2, end - 2
        assert 0 <= first < release < len(groups)
        assert all(sample < threshold for sample in groups[first]), (begin, groups[first])
        assert all(any(sample <= threshold for sample in group) for group in groups[first:release]), (begin, end)
        assert all(sample > threshold for sample in groups[release]), (end, groups[release])
        candidates = [height for height in wire_heights if begin <= height_tick(height) <= end]
        chosen = min(candidates, key=lambda height: (signed_height(height), height_tick(height)))
        maximum = height_tick(chosen)
        partial_last = min(release - 1, maximum - 2)
        full = sum(sum(group) for group in groups[first:release])
        partial = sum(sum(group) for group in groups[first:partial_last + 1])
        result.append((0x11110000 | chosen[1], full & 0xffffffff, partial & 0xffffffff, maximum, begin, end))
    return result


def words_in(records):
    return [tuple(int(word, 16) for word in record) for record in records]


def words_out(records):
    return [[f"{word:08x}" for word in record] for record in records]


def check_region(region, groups, threshold, heights, areas, legacy):
    name = region["case"]
    first, last = region["active_ticks"]
    assert first >= 16 and last <= len(groups) - 16, f"{name} does not have its captured context"
    if not region["wire_height_words"] and not region["wire_area_words"]:
        assert any(sample < threshold for group in groups[first:last] for sample in group), name
        qualifies = any(all(sample < threshold for sample in group) for group in groups[first:last])
        assert qualifies == (name == "qualifying_without_record"), name

    nearby = range(first - 4, last + 4)
    got_heights = [height for height in heights if height_tick(height) - 2 in nearby]
    got_areas = [area for area in areas if area[4] - 2 in nearby]
    wire_heights = words_in(region["wire_height_words"])
    wire_areas = words_in(region["wire_area_words"])
    want_areas = wire_areas if legacy else expected_fixed_areas(wire_areas, wire_heights, groups, threshold)
    assert got_heights == wire_heights, f"{name}\nheight got {words_out(got_heights)}\nexpected {words_out(wire_heights)}"
    excluded = None
    if legacy and region["stale_predecessor_unobserved"]:
        assert len(got_areas) == len(wire_areas) == 1, name
        marker, full, partial, maximum, begin, end = got_areas[0]
        assert full == partial == 0 and not begin <= maximum <= end, name
        excluded = {"captured": wire_areas[0][3], "simulated": maximum}
        got_for_comparison = [(marker, full, partial, wire_areas[0][3], begin, end)]
    else:
        got_for_comparison = got_areas
    assert got_for_comparison == want_areas, f"{name}\narea got {words_out(got_areas)}\nexpected {words_out(want_areas)}"
    return {"case": name, "heights": words_out(got_heights), "areas": words_out(got_areas),
            "excluded_stale_maximum": excluded}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hdl", type=Path, help="directory with TextUtil.vhd and sumarea_module.vhd")
    parser.add_argument("--legacy", action="store_true", help="compare against the original captured output")
    args = parser.parse_args()
    ghdl = os.environ.get("GHDL", "ghdl")
    hdl = args.hdl.resolve()
    bench = HERE / "bench.vhd"
    manifest = json.loads((HERE / "fixtures.json").read_text())
    results = {}
    with TemporaryDirectory(prefix="uem-area-captures-") as tmp:
        work = Path(tmp)
        run(ghdl, work, "-a", *FLAGS, "--work=common", hdl / "TextUtil.vhd")
        run(ghdl, work, "-a", *FLAGS, hdl / "sumarea_module.vhd", bench)
        for fixture in manifest["waveforms"]:
            groups = read_groups(fixture)
            threshold = fixture["threshold"]
            write_stimulus(work / "vectors.txt", groups, fixture["gate_ticks"])
            output = run(ghdl, work, "-r", *FLAGS, "bench", f"-gthreshold={threshold}", "--ieee-asserts=disable")
            heights, areas = read_records(output)
            results[fixture["gate_serial"]] = [check_region(region, groups, threshold, heights, areas, args.legacy)
                                               for region in fixture["regions"]]
        report = {
            "mode": "legacy" if args.legacy else "corrected",
            "ghdl": run(ghdl, work, "--version").splitlines()[0],
            "sha256": {path.name: sha256(path) for path in (hdl / "TextUtil.vhd", hdl / "sumarea_module.vhd",
                                                           bench, Path(__file__), HERE / "fixtures.json")},
            "results": results,
        }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
