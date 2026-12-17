#!/usr/bin/env python3
"""Check FMC to GBE delivery, settings arbitration and end-of-event stop.

Each phase checks external and FE triggers. The raw4-<phase>/raw4.bin
fixture contains the first FE gate's verified UDP payload without headers.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
HDL = HERE.parents[1] / "vivado_project/src/hdl"
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "code"))
from sample_replay import image_words
from sim_stream.run import UNITS, check_warnings, command
from sim_timing.format_check import adc_groups, record
from sim_udp.verify import check_frames


def compile_design(out, simulator, recycled=False, observe_fifo=False, replay=False):
    exe = os.environ.get(simulator.upper(), simulator)
    print(command([exe, "--version"], "version.log").splitlines()[0], flush=True)
    if simulator == "ghdl":
        opts = ["--std=08", "-frelaxed-rules"]
        analyze = [exe, "-a", *opts]
        simulate = [exe, "-r", *opts, f"--workdir={out}", f"-P{out}", "link_tb"]
        run = ["--assert-level=error", "--ieee-asserts=disable-at-0"]
    else:
        opts = ["--std=2008", "-L", str(out)]
        analyze = [exe, *opts, "-a"]
        simulate = [exe, *opts, f"--work=work:{out / 'work'}", "--ieee-warnings=off-at-0", "-e"]
        run = ["link_tb", "-r", "--exit-severity=error", "link_tb"]

    models = [HERE.parent / "sim_udp/fifo_models.vhd"]
    if observe_fifo:
        models.append(HERE / "fifo_observer.vhd")
    readers = [HDL / "recycled_peak.vhd", HDL / "recycled_area_fifo.vhd",
               HDL / "peakfinding.vhd", HDL / "peakdata_stream.vhd"]

    def analyze_lib(lib, files):
        args = analyze.copy()
        args.insert(len(args) if simulator == "ghdl" else -1, f"--work={lib}")
        command([*args, *files], lib + ".log")

    analyze_lib("unisim", [HERE.parent / "sim_trigger/clock_model.vhd"])
    analyze_lib("common", [HDL / "TextUtil.vhd"])
    units = [*UNITS, "iobus_interface", "fmc228", "adc_spi", "lmk_spi", "hmc_spi",
             "uem_acquisition_settings", "replay_presets", "uem_replay_ram", "sumarea_module"]
    analyze_lib("hep337dev", [*(HDL / (u + ".vhd") for u in units),
                             HERE / "jesd_model.vhd", *models, *readers, HDL / "fmc228_interface.vhd"])
    command([*analyze, HERE / "link_tb.vhd"], "bench.log")
    return lambda phase, raw4=False, inject=False: [*simulate, f"-gphase_ps={phase}",
                                      f"-graw4_test={str(raw4).lower()}",
                                      f"-guse_recycled_v2={str(recycled).lower()}",
                                      f"-guse_sample_replay={str(replay).lower()}",
                                      f"-greplay_test={str(inject).lower()}", *run]


def packet(number, sub, nsub, raw, channels):
    words = [] if sub else [0xffffffff]
    words.extend([0xffffff00, 0xf1f2f3f4, 0xfccccc00, sub, number])
    words.extend(raw)
    words.append(0xefefefef)
    for ch in reversed(range(4)):
        words.extend([0xee00eeee | ch << 16, 0xaaaaaaaa, 0xcccccccc])
        for height, _ in channels[ch]:
            words.extend(height)
        words.extend([0xcececece, 0xdddddddd])
        for _, area in channels[ch]:
            words.extend(area)
        words.extend([0xdededede, 0xbbbbbbbb, 0xecececec])
    words.extend([0xedededed, 0xfcfcfc00])
    if sub == nsub - 1:
        words.append(0xfcfcfcfc)
    return struct.pack(f"<{len(words)}I", *words)


def pulse_record(pulse, start, recycled, pipelined=False):
    if pipelined:
        # v29.12 pipelined_v2_timing/link.sh oracle. Each isolated pulse
        # has two preceding and seven following quartets around its minimum.
        samples = [x for row in pulse for x in row]
        offset, lane = divmod(samples.index(min(samples)), 4)
        assert 0 <= offset <= 2
        padding = (2 - offset) * 4
        window = [32] * padding + samples + [32] * (40 - padding - len(samples))
        assert len(window) == 40
        tick = start + offset + 2
        return record(lane, min(samples), sum(window), sum(window[:9 + lane]),
                      tick, tick - 2, tick + 8)
    if recycled:
        # Threshold -500. Sample 5 opens the window two words before
        # this fixture. The last four samples confirm release at 12.
        samples = [32, 32] + [x for row in pulse[:3] for x in row]
        i = samples.index(min(samples))
        offset, lane = divmod(i - 2, 4)
        return record(lane, samples[i], sum(samples), sum(samples[:i + 1]),
                      start + offset + 2, start + 1, start + 5)
    tick = start + 5
    full = sum(pulse[2])
    return record(3, pulse[3][3], full, full, tick, tick - 1, tick)


def expected(recycled=False, pipelined=False):
    # Five equal ADC3 pulses spaced by 32 ADC clocks. Vary the quota, raw
    # enable and first tick across gates, retaining continuous event IDs.
    pulse = [row[3] for row in adc_groups()[18:22]]
    waveform = [(32,) * 4] * 200
    records = []
    for i in range(5):
        start = 18 + 32 * i
        waveform[start:start + 4] = pulse
        records.append(pulse_record(pulse, start, recycled, pipelined))
    number = 0
    for quota, groups, first in [(1, 192, 0), (2, 0, 0), (50, 192, 8), (50, 192, 8)]:
        for sub in range(5):
            number += 1
            raw = []
            if groups and sub == 0:
                raw.extend([0x52415731, groups << 16 | 3, first])
                for quartet in waveform[first:first + groups]:
                    raw.extend(struct.unpack("<2I", struct.pack("<4h", *quartet)))
                raw.append(0xfefefefe)
            peaks = records[sub * quota:(sub + 1) * quota]
            yield packet(number, sub, 5, raw, [[], [], [], peaks])


def expected_fe(recycled=False, pipelined=False):
    def window(first, count, single=None):
        if single is None:
            raw = [0x52415734, count << 16 | 15, first]
            channels = range(4)
        else:
            raw = [0x52415731, count << 16 | single, first]
            channels = [single]
        for ch in channels:
            for tick in range(first, first + count):
                base = 256 * ((tick * (1, 3, 5, 7)[ch]) % 128) + 64 * ch - 384
                samples = struct.pack("<4h", base, base + 16, base + 32, base + 48)
                raw.extend(struct.unpack("<2I", samples))
        return [*raw, 0xfefefefe]

    # After the 128 ramp ticks and 32 idle ticks, the four ADCs receive
    # identical pulses spaced four ticks apart, repeated every 32 ticks.
    pulse = [row[3] for row in adc_groups()[18:22]]
    peaks = [[] for _ in range(4)]
    for ch in range(4):
        for i in range(25):
            start = 160 + 4 * ch + 32 * i
            peaks[ch].append(pulse_record(pulse, start, recycled, pipelined))
    empty = [()] * 4
    yield packet(1, 0, 1, window(0, 128), peaks)
    yield packet(2, 0, 2, window(2, 3), empty)
    yield packet(3, 1, 2, [], empty)
    yield packet(4, 0, 1, window(2, 0), empty)
    yield packet(5, 0, 1, window(0, 3, single=2), empty)


def replay_packets():
    """Rebuild all four RAW4 channels independently of the VHDL test source."""
    fixtures = HERE.parent / "sim_replay"
    adc = [int(x) for x in (fixtures / "input.txt").read_text().split()]
    patterns = [adc[i : i + 512] for i in range(0, 2048, 512)]
    reference = json.loads((fixtures / "expected.json").read_text())
    for samples, ref in zip(patterns, reference, strict=True):
        assert hashlib.sha256(struct.pack("<512h", *samples)).hexdigest() == ref["hash"]

    # An independent upload has a tied minimum split across a quartet boundary.
    custom = [16 + i % 29 for i in range(512)]
    custom[68:76] = [-600, -900, -1300, -1901, -1901, -1400, -1000, -600]
    patterns.extend([custom, patterns[1], None])
    reference.extend(
        [
            {
                "heights": [(71, -1901, None)],
                "areas": [(60, 100, 71, -1901, sum(custom[60:100]), sum(custom[60:72]), None)],
            },
            reference[1],
            {"heights": [], "areas": []},
        ]
    )
    blob = struct.pack("<512h", *custom)
    with Path("upload.hex").open("w") as f:
        for address, half in image_words(blob):
            print(f"{address:08x} {half:08x}", file=f)
        print(f"{zlib.crc32(blob):08x}", file=f)

    for index, (pattern, ref) in enumerate(zip(patterns, reference, strict=True), 1):
        # In gate 6 only, the PMT begins after a complete blank slot.
        first = 128 if index == 6 else 0
        raw = [0x52415734, 128 << 16 | 15, first]
        for ch in range(4):
            samples = [
                256 * ((8 + t % 8) * (2 * ch + 1)) + 64 * ch - 384 + 16 * lane
                for t in range(128)
                for lane in range(4)
            ]
            if first:
                samples = [32] * 512
            if ch == 3 and pattern is not None:
                samples = pattern
            raw.extend(struct.unpack("<256I", struct.pack("<512h", *samples)))
        raw.append(0xFEFEFEFE)
        heights = [
            ([0x40000000 | (pos % 4) << 28 | (first + pos // 4 + 2), val & 0xFFFF], [])
            for pos, val, _ in ref["heights"]
        ]
        areas = [
            (
                [],
                [
                    0x11110000 | (val & 0xFFFF),
                    full & 0xFFFFFFFF,
                    part & 0xFFFFFFFF,
                    first + low // 4 + 2,
                    first + start // 4 + 2,
                    first + stop // 4 + 2,
                ],
            )
            for start, stop, low, val, full, part, _ in ref["areas"]
        ]
        yield packet(index, 0, 1, raw, [[], [], [], heights + areas])


def run_phase(out, phase, simulate, raw4=False, recycled=False, pipelined=False, inject=False):
    work = out / (f"replay-{phase}" if inject else f"raw4-{phase}" if raw4 else f"phase-{phase}")
    work.mkdir()
    os.chdir(work)
    print(work.name, "GMII phase", phase, "ps", flush=True)
    oracle = expected_fe if raw4 else expected
    packets = list(replay_packets() if inject else oracle(recycled, pipelined))
    text = command(simulate(phase, raw4, inject), "sim.log")
    assert text.count("PASS ") == 3
    # The first four unfilled sample comparisons precede the first reset.
    check_warnings(
        "\n".join(
            line
            for line in text.splitlines()
            if not ('NUMERIC_STD."<="' in line and re.search(r"(?:@| )(?:2|6|10|14)ns[+:]", line))
        )
    )
    check_frames(packets, 0, text)
    wire = Path("wire.hex").read_text()
    rows = wire.splitlines()
    for row in rows:
        frame = bytes.fromhex(row)
        assert frame[8:20].hex() == "00133a07f441008055ec000c"
        assert frame[34:46].hex() == "c0a828f5c0a828fa27112712"
    if raw4:
        # Keep one verified little-endian UDP payload for downstream decoders.
        Path("raw4.bin").write_bytes(bytes.fromhex(rows[0])[50:-4])
    return {
        "phase_ps": phase,
        "raw4": raw4 or inject,
        "replay": inject,
        "frames": len(rows),
        "wire_sha256": hashlib.sha256(wire.encode()).hexdigest(),
    }


def main():
    if not __debug__:
        raise RuntimeError("Run without Python assertion optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", choices=["ghdl", "nvc"], default="ghdl")
    detector = parser.add_mutually_exclusive_group()
    detector.add_argument("--recycled-v2", action="store_true", help="exercise the earlier Recycled v2 detector")
    detector.add_argument("--pipelined-v2", action="store_true", help="exercise the v29.12 pipelined detector")
    parser.add_argument("--sample-replay", action="store_true", help="exercise input-4 replay and pipelined v2")
    parser.add_argument("--observe-fifo", action="store_true", help="trace FIFO pins for the reset checker")
    parser.add_argument("--phase-ps", type=int, choices=range(500, 8000, 1000),
                        action="append", help="select GMII phase(s) in both trigger modes, repeatable")
    parser.add_argument("out", nargs="?", type=Path, help="new directory for source adapters, logs and wire captures")
    args = parser.parse_args()
    if args.sample_replay and args.recycled_v2:
        parser.error("--sample-replay requires the pipelined detector")
    pipelined = args.pipelined_v2 or args.sample_replay
    if args.observe_fifo and (not pipelined or args.simulator != "ghdl"):
        parser.error("--observe-fifo requires --pipelined-v2 and GHDL")
    out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="uem-link-"))
    if args.out:
        out.mkdir()
    print("Link simulation output in", out, flush=True)
    os.chdir(out)
    simulate = compile_design(out, args.simulator, args.recycled_v2 or pipelined, args.observe_fifo, args.sample_replay)
    phases = args.phase_ps or range(500, 8000, 1000)
    runs = []
    modes = [(False, True)] if args.sample_replay else []
    for raw4, inject in modes + [(False, False), (True, False)]:
        mode_runs = [run_phase(out, phase, simulate, raw4, args.recycled_v2, pipelined, inject)
                     for phase in phases]
        assert len({row["wire_sha256"] for row in mode_runs}) == 1
        runs.extend(mode_runs)
    if args.sample_replay:
        print("PASS seven replay and bypass frames per GMII phase")
    (out / "results.json").write_text(json.dumps(runs, indent=2) + "\n")
    print("PASS IO bus, external and FE triggers, four-channel peaks, RAW1, RAW4, GMII and stop")


if __name__ == "__main__":
    main()
