#!/usr/bin/env python3
"""Run signed ADC words through the peak logic, formatter and GMII simulation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
UDP = HERE.parent / "sim_udp"
HDL = HERE.parents[1] / "vivado_project/src/hdl"
sys.path.insert(0, str(HERE.parent))
from sim_udp.verify import check_frames

GHDL = os.environ.get("GHDL", "ghdl")
FLAGS = ("--std=08", "-frelaxed-rules")
PEDESTAL = (32,) * 4
# The short4_release witness in sim_compare/short_area. Permutations keep
# the sum and selected value, and give one distinct output lane per channel.
PULSE = ((-1360, 0, -1184, -1168), (-1792, 0, -1792, -2256),
         (-2144, -1952, -1632, -2176), (-160, -144, -192, -176))
PERMUTATIONS = (
    ((0, 1, 2, 3),) * 4,
    ((1, 0, 2, 3),) * 4,
    ((1, 2, 0, 3),) * 4,
    ((1, 3, 2, 0), (1, 2, 0, 3), (0, 1, 2, 3), (1, 2, 3, 0)),
)


def compile_path(target):
    # The unseeded run uses the source verbatim. To test the upper nibble
    # quickly, advance only the first tick after the normal pipeline warmup.
    # The long_gate test independently runs 300 million simulated clock edges.
    analyzer = HDL / "sumarea_module.vhd"
    if target not in (None, 23):
        source = analyzer.read_text()
        anchor = "wire_tick <= wire_tick;"
        assert source.count(anchor) == 1
        analyzer = Path("sumarea_module.vhd")
        analyzer.write_text(source.replace(anchor, f'wire_tick <= x"{target - 23 + 5:08x}";'))

    # Match the UDP regression's FIFO model and scratch adaptations. Exclude
    # its record injector so that real ADC samples drive the production logic.
    models = (UDP / "fifo_models.vhd").read_text()
    assert models.count("entity sumarea_module is") == 1
    Path("fifos.vhd").write_text(models[:models.rindex("library ieee;")])
    for unit in ("peakfinding", "peakdata_stream"):
        text = (HDL / (unit + ".vhd")).read_text()
        text = re.sub(r"^ +count <= count - ?1;", "", text, flags=re.MULTILINE)
        text = re.sub(r"(outreq[0-3] : out std_logic);", r"\1 := '0';", text)
        Path(unit + ".vhd").write_text(text)
    units = ("uem_raw_readout", "event_module", "lfsr_n", "gbe_stream_buffer",
             "streampkt", "add8", "ipheader", "txether", "crc32")
    subprocess.run([GHDL, "-a", *FLAGS, "--work=common", HDL / "TextUtil.vhd"], check=True)
    subprocess.run([GHDL, "-a", *FLAGS, "fifos.vhd", analyzer, "peakfinding.vhd", "peakdata_stream.vhd",
                    *(HDL / f"{name}.vhd" for name in units), UDP / "gmii_tb.vhd"], check=True)


def adc_groups():
    rows = []
    for index in range(64):
        if 18 <= index <= 21:
            step = index - 18
            rows.append([tuple(PULSE[step][i] for i in order[step]) for order in PERMUTATIONS])
        else:
            rows.append([PEDESTAL] * 4)
    return rows


def record(lane, sample, full, partial, maximum, begin, end):
    height = [0x40000000 | lane << 28 | maximum & 0x0fffffff,
              (maximum >> 28) << 16 | sample & 0xffff]
    area = [0x11110000 | sample & 0xffff, full & 0xffffffff, partial & 0xffffffff,
            maximum, begin, end]
    return height, area


def marker_sums():
    # Four synthetic transport waveforms from the short_area rail witness.
    # Adjust just the last quartet so a full signed sum equals a delimiter.
    # All gates stay short and use the unmodified analyzer.
    markers = (0xdededede, 0xfcfcfcfc, 0xcececece, 0xedededed)
    pulses, records = [], []
    for marker in markers:
        groups, rest = divmod(2**32 - marker, 4 * 32768)
        tail = tuple(-(rest // 4) - int(i < rest % 4) for i in range(4))
        assert all(-32768 <= sample < -500 for sample in tail)
        pulse = [(-32768,) * 4] * groups + [tail]
        full = sum(map(sum, pulse))
        assert full & 0xffffffff == marker
        pulses.append(pulse)
        records.append(record(0, -32768, full, sum(map(sum, pulse[:3])), 32, 30, 30 + len(pulse)))
    rows = [[PEDESTAL] * 4 for _ in range(64 + max(map(len, pulses)))]
    for ch, pulse in enumerate(pulses):
        rows[26][ch] = (-768, 32, 32, 32)
        rows[27][ch] = (-1024, 32, 32, 32)
        for i, group in enumerate(pulse, 28):
            rows[i][ch] = group
    return rows, records


def expected(rows, groups, records):
    for subevent in range(5):
        words = [0xffffffff] if subevent == 0 else []
        words.extend([0xffffff00, 0xf1f2f3f4, 0xfccccc00, subevent, subevent + 1])
        if groups and subevent == 0:
            words.extend([0x52415731, groups << 16 | 3, 0])
            for row in rows[:groups]:
                words.extend(struct.unpack("<2I", struct.pack("<4h", *row[3])))
            words.append(0xfefefefe)
        words.append(0xefefefef)
        for ch in reversed(range(4)):
            words.extend([0xee00eeee | ch << 16, 0xaaaaaaaa, 0xcccccccc])
            if subevent == 0:
                words.extend(records[ch][0])
            words.extend([0xcececece, 0xdddddddd])
            if subevent == 0:
                words.extend(records[ch][1])
            words.extend([0xdededede, 0xbbbbbbbb, 0xecececec])
        words.extend([0xedededed, 0xfcfcfc00])
        if subevent == 4:
            words.append(0xfcfcfcfc)
        yield struct.pack(f"<{len(words)}I", *words)


def run(out, target):
    name = "marker-sums" if target is None else f"tick-{target:08x}"
    work = out / name
    work.mkdir()
    os.chdir(work)
    compile_path(target)
    if target is None:
        rows, records = marker_sums()
    else:
        rows = adc_groups()
        records = []
        for ch in range(4):
            full = sum(rows[20][ch])
            records.append(record(ch, rows[21][ch][ch], full, full, target, target - 1, target))
    groups = len(rows) if target == 23 else 0
    with Path("gates.txt").open("w") as stream:
        for row in rows:
            print(*(struct.pack("<4h", *q)[::-1].hex() for q in row), file=stream)
    result = subprocess.run(
        [GHDL, "-r", *FLAGS, "gmii_tb", "-guse_waveform=true", "-gsubevents=5",
         "-gheights=1", "-gareas=1", f"-graw_groups={groups}",
         "--assert-level=error", "--ieee-asserts=disable-at-0"],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=90,
    )
    Path("sim.log").write_text(result.stdout)
    result.check_returncode()
    for line in result.stdout.splitlines():
        if "warning" not in line.lower():
            continue
        # Legacy CRC startup and an unfilled sample pipeline during reset.
        if "@4ns:" in line and "NUMERIC_STD.TO_INTEGER" in line:
            continue
        if re.search(r"@(2|6|10|14)ns:", line) and 'NUMERIC_STD."<="' in line:
            continue
        raise AssertionError(line)
    packets = list(expected(rows, groups, records))
    check_frames(packets, 0, result.stdout)
    event = b"".join(bytes.fromhex(line)[50:-4] for line in Path("wire.hex").read_text().splitlines())
    Path("event.bin").write_bytes(event)
    print(f"PASS {name} four channels, RAW1 groups {groups}, signed area and GMII", flush=True)
    return dict(name=name, target=target, lengths=list(map(len, packets)), sha256=hashlib.sha256(event).hexdigest())


def main():
    if not __debug__:
        raise RuntimeError("Run without Python assertion optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir()
    targets = [23, 0x0fffffff, 0x10000000, 0x10000001, 0x1111ff60, 300000000,
               0x7fffffff, 0x80000000, 0xdededede, 0xfcfcfcfc, 0xffffffff]
    # Values above 300,000,000 are synthetic field checks only. Cover every
    # upper nibble independently of the maximum accepted gate setting.
    covered = {target >> 28 for target in targets}
    targets.extend((upper << 28) + 23 for upper in range(16) if upper not in covered)
    cases = [run(out, target) for target in [*targets, None]]
    (out / "results.json").write_text(json.dumps(cases, indent=2) + "\n")


if __name__ == "__main__":
    main()
