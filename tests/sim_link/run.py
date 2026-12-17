#!/usr/bin/env python3
"""Check FMC to GBE delivery, settings arbitration and end-of-event stop.

Each phase checks external and FE triggers. The raw4-<phase>/raw4.bin
fixture contains the first FE gate's verified UDP payload without headers.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HDL = HERE.parents[1] / "vivado_project/src/hdl"
sys.path.insert(0, str(HERE.parent))
from sim_stream.run import UNITS, check_warnings, command
from sim_timing.format_check import adc_groups, record
from sim_udp.verify import check_frames


def compile_design(out, simulator, recycled=False, observe_fifo=False):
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
             "uem_acquisition_settings", "sumarea_module"]
    analyze_lib("hep337dev", [*(HDL / (u + ".vhd") for u in units),
                             HERE / "jesd_model.vhd", *models, *readers, HDL / "fmc228_interface.vhd"])
    command([*analyze, HERE / "link_tb.vhd"], "bench.log")
    return lambda phase, raw4=False: [*simulate, f"-gphase_ps={phase}",
                                      f"-graw4_test={str(raw4).lower()}",
                                      f"-guse_recycled_v2={str(recycled).lower()}", *run]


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


def run_phase(out, phase, simulate, raw4=False, recycled=False, pipelined=False):
    work = out / (f"raw4-{phase}" if raw4 else f"phase-{phase}")
    work.mkdir()
    os.chdir(work)
    print(work.name, "GMII phase", phase, "ps", flush=True)
    text = command(simulate(phase, raw4), "sim.log")
    assert text.count("PASS ") == 3
    # The first four unfilled sample comparisons precede the first reset.
    check_warnings("\n".join(
        line for line in text.splitlines()
        if not ('NUMERIC_STD."<="' in line and re.search(r"(?:@| )(?:2|6|10|14)ns[+:]", line))
    ))
    oracle = expected_fe if raw4 else expected
    check_frames(list(oracle(recycled, pipelined)), 0, text)
    wire = Path("wire.hex").read_text()
    rows = wire.splitlines()
    for row in rows:
        frame = bytes.fromhex(row)
        assert frame[8:20].hex() == "00133a07f441008055ec000c"
        assert frame[34:46].hex() == "c0a828f5c0a828fa27112712"
    if raw4:
        # Keep one verified little-endian UDP payload for downstream decoders.
        Path("raw4.bin").write_bytes(bytes.fromhex(rows[0])[50:-4])
    return dict(phase_ps=phase, raw4=raw4, frames=len(rows),
                wire_sha256=hashlib.sha256(wire.encode()).hexdigest())


def main():
    if not __debug__:
        raise RuntimeError("Run without Python assertion optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", choices=["ghdl", "nvc"], default="ghdl")
    detector = parser.add_mutually_exclusive_group()
    detector.add_argument("--recycled-v2", action="store_true", help="exercise the earlier Recycled v2 detector")
    detector.add_argument("--pipelined-v2", action="store_true", help="exercise the v29.12 pipelined detector")
    parser.add_argument("--observe-fifo", action="store_true", help="trace FIFO pins for the reset checker")
    parser.add_argument("--phase-ps", type=int, choices=range(500, 8000, 1000),
                        action="append", help="select GMII phase(s) in both trigger modes, repeatable")
    parser.add_argument("out", nargs="?", type=Path, help="new directory for source adapters, logs and wire captures")
    args = parser.parse_args()
    if args.observe_fifo and (not args.pipelined_v2 or args.simulator != "ghdl"):
        parser.error("--observe-fifo requires --pipelined-v2 and GHDL")
    out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="uem-link-"))
    if args.out:
        out.mkdir()
    print("Link simulation output in", out, flush=True)
    os.chdir(out)
    simulate = compile_design(out, args.simulator, args.recycled_v2 or args.pipelined_v2, args.observe_fifo)
    phases = args.phase_ps or range(500, 8000, 1000)
    runs = []
    for raw4 in (False, True):
        mode_runs = [run_phase(out, phase, simulate, raw4, args.recycled_v2, args.pipelined_v2)
                     for phase in phases]
        assert len({row["wire_sha256"] for row in mode_runs}) == 1
        runs.extend(mode_runs)
    (out / "results.json").write_text(json.dumps(runs, indent=2) + "\n")
    print("PASS IO bus, external and FE triggers, four-channel peaks, RAW1, RAW4, GMII and stop")


if __name__ == "__main__":
    main()
