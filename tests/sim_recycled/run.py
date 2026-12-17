#!/usr/bin/env python3
"""Check Recycled v2 through the peak reader with GHDL and modeled FIFO IP."""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HDL = HERE.parents[1] / "vivado_project/src/hdl"


def height(index, value):
    tick = index // 4 + 2
    return [0x40000000 | (index % 4) << 28 | (tick & 0xfffffff),
            (tick >> 28) << 16 | (value & 0xffff)]


def area(first, stop, low, value, total, partial):
    return [0x11110000 | (value & 0xffff), total & 0xffffffff, partial & 0xffffffff,
            low // 4 + 2, first // 4 + 2, (stop + 3) // 4 + 2]


def records(samples, pulses):
    """Hand-specified half-open areas and local trough indices, independent sums."""
    heights, areas = [], []
    for first, stop, troughs in pulses:
        for index in troughs:
            heights.extend(height(index, samples[index]))
        low = min(range(first, stop), key=samples.__getitem__)
        areas.extend(area(first, stop, low, samples[low],
                          sum(samples[first:stop]), sum(samples[first:low + 1])))
    return heights, areas


def records_for_hits(x, peaks):
    """Compute signed charges from the union of [group-2, group+8) windows."""
    windows = []
    for p in peaks:
        b = max(0, p // 4 * 4 - 8)
        e = min(len(x), p // 4 * 4 + 32)
        if windows and b <= windows[-1][1]:
            windows[-1][1] = e
            windows[-1][2].append(p)
        else:
            windows.append([b, e, [p]])
    return records(x, windows)


def directed():
    def case(name, x, peaks=(), level=-100, abort=False):
        return name, x, records_for_hits(x, peaks), level, abort

    for k in range(4):
        for start in (64, 128):
            x = [16] * (start + 64)
            p = start + k
            x[p - 3 : p + 2] = [-5799, -5840, -5920, -6001, -6001]
            yield case(f"tie-{start}-{k}", x, [p], -5600)
        x = [0] * 128
        p = 124 + k
        x[p - 4 : p + 1] = [-5601, -5602, -5603, -5610, -5701]
        yield case(f"last-{k}", x, [p], -5600)
    for gap in (8, 12, 20, 36, 40, 44, 48, 80):
        x = [0] * 224
        for p in (65, 65 + gap):
            x[p - 1 : p + 4] = [-760, -1951, -950, -760, -640]
        yield case(f"pair-{gap}", x, [65, 65 + gap])
    x = [0] * 64 + [-5500] * 8 + [0] * 56
    yield case("cut-reject", x, [], -5600)
    yield case("cut-accept", x, [64], -100)
    yield case("clear", x, [], -100, True)
    yield case("empty", [])
    yield case("quiet", [64] * 128)
    # A tag beyond 16 bits catches accidental truncation in a long gate.
    x = [0] * (2**18 + 160)
    x[-68:-64] = [-860, -2201, -2200, -788]
    yield case("long", x, [len(x) - 67])
    # The bench trigger isn't the PMT stimulus. Preserve two independent
    # 100 us controls. A narrow pulse of the same depth should be counted on
    # every cycle. A 480-code 848 ns slope cannot satisfy the renewed drop.
    x = [0] * 100000
    peaks = list(range(848, len(x), 1696))
    for p in peaks:
        x[p - 3 : p + 2] = [-5620, -5998, -6340, -7680, -6740]
    yield case("periodic-fast", x, peaks, -5600)

    x = [-16 * max(0, 480 - abs(i % 1696 - 848) * 480 // 848) for i in range(100000)]
    yield case("slow-ramp-exclusion", x, [], -5600)


def vectors(directory):
    raw = (directory / "raw.i16le").read_bytes()
    for c in json.loads((directory / "cases.json").read_text()):
        blob = raw[c["offset"] : c["offset"] + 2 * c["N"]]
        assert hashlib.sha256(blob).hexdigest() == c["sha256"]
        yield c, struct.unpack(f"<{c['N']}h", blob)


def trains(directory):
    # Positions from the isolated pipelined detector, keyed by i16le digest.
    # Compute the reader words and charge afresh from the original samples.
    reference = {}
    for row in (HERE / "pipelined_train_hits.txt").read_text().splitlines():
        digest, *indices = row.split()
        reference[digest] = list(map(int, indices))
    checked = set()
    for c, x in vectors(directory):
        peaks = reference[c["sha256"]]
        checked.add(c["sha256"])
        yield f"train-{c['id']}", x, records_for_hits(x, peaks), -100, False
    assert checked == reference.keys()


def windows(directory):
    count = 0
    for c, x in vectors(directory):
        if c.get("kind") != "regression" or c["mode"] not in ("exact", "permuted"):
            continue
        # Each fixture has one isolated trough. Ties go to the first minimum.
        low = x.index(min(x))
        yield c["label"], x, records_for_hits(x, [low]), -100, False
        count += 1
    assert count == 14


def compile_design(ghdl, out, flags, netlist):
    detector = [HDL / "recycled_peak.vhd", HDL / "recycled_area_fifo.vhd"]
    if netlist:
        # Keep vendor FIFOs as components. Bind them to the same simulation
        # models when reanalyzing the two structural VHDL netlists.
        subprocess.run([ghdl, "-a", "--std=93", *detector], cwd=out, check=True)
        detector = [out / src.name for src in detector]
        for src in detector:
            with src.open("w") as dest:
                subprocess.run([ghdl, "--synth", "--std=93", "--no-formal", src.stem],
                               cwd=out, stdout=dest, check=True)
    subprocess.run([ghdl, "-a", *flags, "--work=common", HDL / "TextUtil.vhd"], cwd=out, check=True)
    subprocess.run([ghdl, "-a", *flags, HERE.parent / "sim_udp/fifo_models.vhd",
                    HDL / "sumarea_module.vhd", *detector, HDL / "peakfinding.vhd",
                    HERE / "recycled_tb.vhd"], cwd=out, check=True)


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trains", type=Path, help="optional archived 400-train vector directory")
    parser.add_argument("--windows", type=Path, help="optional recorded regression vector directory")
    parser.add_argument("--netlist", action="store_true", help="simulate GHDL synthesis output")
    args = parser.parse_args()
    suites = {"directed": list(directed())}
    if args.trains:
        suites["train"] = list(trains(args.trains))
    if args.windows:
        suites["recorded"] = list(windows(args.windows))
    cases = [case for rows in suites.values() for case in rows]
    out = Path(tempfile.mkdtemp(prefix="uem-recycled-rtl."))
    print("Output in", out, flush=True)
    expected = []
    with (out / "gates.txt").open("w") as f:
        for name, x, (heights, areas), level, abort in cases:
            assert len(x) % 4 == 0
            quota = max(len(heights)//2, len(areas)//6) + 2
            print(len(x)//4, level, quota, int(abort), file=f)
            for i in range(0, len(x), 4):
                a, b, c, d = x[i:i+4]
                print(struct.pack(">4h", b, a, d, c).hex(), file=f)
            words = [0xaaaaaaaa, 0xcccccccc, *heights, 0xcececece,
                     0xdddddddd, *areas, 0xdededede, 0xbbbbbbbb]
            expected.append("".join(f"{word:08X}" for word in words))
    (out / "cases.txt").write_text("".join(row[0] + "\n" for row in cases))
    (out / "expected.hex").write_text("\n".join(expected) + "\n")
    ghdl = os.environ.get("GHDL", "ghdl")
    flags = ["--std=08", "-frelaxed-rules"]
    compile_design(ghdl, out, flags, args.netlist)
    with (out / "sim.log").open("w") as log:
        subprocess.run([ghdl, "-r", *flags, "recycled_tb", "--assert-level=error",
                        "--ieee-asserts=disable-at-0"], cwd=out, stdout=log, check=True)
    actual = (out / "readout.hex").read_text().splitlines()
    assert len(actual) == len(expected)
    for (name, *_), got, want in zip(cases, actual, expected):
        if got != want:
            word = next(i for i in range(0, max(len(got), len(want)), 8) if got[i:i+8] != want[i:i+8])
            raise AssertionError(f"{name} word {word//8}: got {got[word:word+48]}, expected {want[word:word+48]}")
    for group, rows in suites.items():
        print(f"PASS {group} {len(rows)} gates, {sum(len(r[2][0])//2 for r in rows)} heights, "
              f"{sum(len(r[2][1])//6 for r in rows)} areas")


if __name__ == "__main__":
    main()
