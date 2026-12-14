#!/usr/bin/env python3
"""Check real FMC to GBE delivery, settings arbitration and end-of-event stop."""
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


def compile_design(out, simulator):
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

    # As in sim_timing, keep the FIFO models and remove the test record
    # injector, so that all peak records come from the real sumarea_module.
    models = HERE.parent / "sim_udp/fifo_models.vhd"
    source = models.read_text()
    if "entity sumarea_module is" in source:
        models = Path("fifos.vhd")
        models.write_text(source[:source.rindex("library ieee;")])
    readers = []
    for unit in ("peakfinding.vhd", "peakdata_stream.vhd"):
        path = HDL / unit
        source = path.read_text()
        # Older readers have dead constrained decrements. Keep the same
        # scratch-only adaptation as sim_udp until those counters are gone.
        text, count = re.subn(r"^ +count <= count - ?1;", "", source, flags=re.MULTILINE)
        if count:
            assert count == (2 if unit == "peakfinding.vhd" else 4)
            path = Path(unit)
            path.write_text(re.sub(r"(outreq[0-3] : out std_logic);", r"\1 := '0';", text))
        readers.append(path)

    def analyze_lib(lib, files):
        args = analyze.copy()
        args.insert(len(args) if simulator == "ghdl" else -1, f"--work={lib}")
        command([*args, *files], lib + ".log")

    analyze_lib("unisim", [HERE.parent / "sim_trigger/clock_model.vhd"])
    analyze_lib("common", [HDL / "TextUtil.vhd"])
    units = [*UNITS, "iobus_interface", "fmc228", "adc_spi", "lmk_spi", "hmc_spi",
             "uem_acquisition_settings", "sumarea_module"]
    analyze_lib("hep337dev", [*(HDL / (u + ".vhd") for u in units),
                             HERE / "jesd_model.vhd", models, *readers, HDL / "fmc228_interface.vhd"])
    command([*analyze, HERE / "link_tb.vhd"], "bench.log")
    return lambda phase: [*simulate, f"-gphase_ps={phase}", *run]


def expected():
    # Five equal ADC3 pulses spaced by 32 ADC clocks. Vary the quota, raw
    # enable and first tick across gates, retaining continuous event IDs.
    pulse = [row[3] for row in adc_groups()[18:22]]
    waveform = [(32,) * 4] * 200
    records = []
    for i in range(5):
        start = 18 + 32 * i
        waveform[start:start + 4] = pulse
        tick = start + 5
        full = sum(pulse[2])
        records.append(record(3, pulse[3][3], full, full, tick, tick - 1, tick))
    number = 0
    for quota, groups, first in [(1, 192, 0), (2, 0, 0), (50, 192, 8), (50, 192, 8)]:
        for sub in range(5):
            number += 1
            words = [] if sub else [0xffffffff]
            words.extend([0xffffff00, 0xf1f2f3f4, 0xfccccc00, sub, number])
            if groups and sub == 0:
                words.extend([0x52415731, groups << 16 | 3, first])
                for quartet in waveform[first:first + groups]:
                    words.extend(struct.unpack("<2I", struct.pack("<4h", *quartet)))
                words.append(0xfefefefe)
            words.append(0xefefefef)
            for ch in reversed(range(4)):
                peaks = records[sub * quota:(sub + 1) * quota] if ch == 3 else []
                words.extend([0xee00eeee | ch << 16, 0xaaaaaaaa, 0xcccccccc])
                for height, _ in peaks:
                    words.extend(height)
                words.extend([0xcececece, 0xdddddddd])
                for _, area in peaks:
                    words.extend(area)
                words.extend([0xdededede, 0xbbbbbbbb, 0xecececec])
            words.extend([0xedededed, 0xfcfcfc00])
            if sub == 4:
                words.append(0xfcfcfcfc)
            yield struct.pack(f"<{len(words)}I", *words)


def run_phase(out, phase, simulate):
    work = out / f"phase-{phase}"
    work.mkdir()
    os.chdir(work)
    print("GMII phase", phase, "ps", flush=True)
    text = command(simulate(phase), "sim.log")
    assert text.count("PASS ") == 3
    # The first four unfilled sample comparisons precede the first reset.
    check_warnings("\n".join(
        line for line in text.splitlines()
        if not ('NUMERIC_STD."<="' in line and re.search(r"(?:@| )(?:2|6|10|14)ns[+:]", line))
    ))
    check_frames(list(expected()), 0, text)
    wire = Path("wire.hex").read_text()
    for row in wire.splitlines():
        frame = bytes.fromhex(row)
        assert frame[8:20].hex() == "00133a07f441008055ec000c"
        assert frame[34:46].hex() == "c0a828f5c0a828fa27112712"
    return dict(phase_ps=phase, frames=len(wire.splitlines()), wire_sha256=hashlib.sha256(wire.encode()).hexdigest())


def main():
    if not __debug__:
        raise RuntimeError("Run without Python assertion optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", choices=["ghdl", "nvc"], default="ghdl")
    parser.add_argument("out", nargs="?", type=Path, help="new directory for source adapters, logs and wire captures")
    args = parser.parse_args()
    out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="uem-link-"))
    if args.out:
        out.mkdir()
    print("Link simulation output in", out, flush=True)
    os.chdir(out)
    simulate = compile_design(out, args.simulator)
    runs = [run_phase(out, phase, simulate) for phase in range(500, 8000, 1000)]
    assert len({row["wire_sha256"] for row in runs}) == 1
    (out / "results.json").write_text(json.dumps(runs, indent=2) + "\n")
    print("PASS IO bus, FMC trigger and configuration, ADC3 peaks, RAW1, GMII and stop")


if __name__ == "__main__":
    main()
