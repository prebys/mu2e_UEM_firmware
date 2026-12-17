"""Drive the earliest v29.12 peak through the reader with native and extended reset."""
import argparse
import os
import subprocess
from pathlib import Path

from run import HERE, check_spacing, compile_design, records, verify, write_cases


def boundary_cases():
    # Baseline warm-up permits the first eight-sample opening ending at
    # sample 56 (zero based). Its first eligible trough is sample 49.
    # Shift one pulse from just outside through all four ADC lanes.
    for p in range(48, 53):
        x = [0] * 60
        x[p:p+8] = [-2048] + [-768] * 7
        windows = [] if p == 48 else [(40 if p < 52 else 44, 60, [p])]
        yield f"early-{p}", x, records(x, windows), -100, False

    # A second distinct area must reach bank 1. Rearm with a quiet gate
    # so stale words from either bank cannot masquerade as a new record.
    x = [0] * 96
    x[49:57] = [-2048] + [-768] * 7
    x[89:93] = [-896] * 3 + [-2176]
    yield "both-banks", x, records(x, [(40, 80, [49]), (84, 96, [92])]), -100, False
    # Distinct depths expose lost, reordered and duplicate records. The
    # first 13 heights and two areas precede the ordinary guard boundary.
    # Tick 66 adds a height as the first buffered words start draining.
    x = [0] * 480
    windows = [(40, 104, list(range(49, 74, 8))),
               (108, 172, list(range(117, 142, 8))),
               (176, 400, list(range(185, 370, 8))),
               (404, 444, [413])]
    for i, p in enumerate(p for _, _, group in windows for p in group):
        x[p:p+8] = [-2048 - 16*i] + [-768] * 7
    yield "dense", x, records(x, windows), -100, False
    yield "quiet-rearm", [0] * 96, ([], []), -100, False


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--minimum-ns", type=int, required=True)
    # Retain the old model, both reproductions of lost records, the
    # archived long-reset observation (20 clocks), and a post-guard stall.
    parser.add_argument("--recovery-ns", type=int, action="append")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir()
    ghdl = os.environ.get("GHDL", "ghdl")
    flags = ["--std=08", "-frelaxed-rules"]
    cases = list(boundary_cases())
    expected = write_cases(out, cases)
    compile_design(ghdl, out, flags, False)
    check_spacing(ghdl, out, flags)
    subprocess.run([ghdl, "-a", *flags, HERE.parent / "sim_link/fifo_observer.vhd",
                    HERE / "overlap.vhd"], cwd=out, check=True)
    for phase in range(500, 8000, 1000):
        # Test the observed 36 ns rapid rearm and a synthetic 4 ns gap.
        # Drive the native reset controller in both recovery scenarios.
        trials = [(0, 0, 0)]
        for delay in args.recovery_ns or (20, 24, 72, 80, 272):
            trials.extend([(args.minimum_ns, 0, delay), (0, 9, delay), (0, 1, delay)])
        for width, gap, recovery in trials:
            name = f"{phase}-{width}" if not gap else f"{phase}-rearm-{gap}"
            if recovery:
                name += f"-full-{recovery}"
            print(f"Run {name}, modeled FULL {recovery} ns", flush=True)
            with (out / f"{name}.log").open("w") as log:
                subprocess.run([ghdl, "-r", *flags, "overlap_tb", f"-gminimum_ns={width}",
                                f"-grecovery_ns={recovery}", f"-gphase_ps={phase}", f"-grearm_ticks={gap}",
                                "--assert-level=error", "--ieee-asserts=disable-at-0"],
                               stdout=log, cwd=out, check=True)
            verify(out, cases, expected)
            # With a stall longer than the 48 ns rearm gap, FULL stays
            # high across both pulses. The second release restarts its timer.
            if recovery:
                ready = (out / f"{name}.log").read_text().count(f"FULL_READY {recovery}\n")
                assert ready == len(cases) * (6 if gap and recovery <= 48 else 3), f"{name}: {ready} FULL releases"
            (out / "readout.hex").rename(out / f"{name}.hex")
            print(f"PASS overlap {name} exact readout for {len(cases)} gates")

    # Bind synthetic saturation sources only after the actual detector
    # sweep. Keep the same serializer, staging queues and formatter.
    subprocess.run([ghdl, "-a", *flags, HERE / "capacity_tb.vhd"], cwd=out, check=True)
    subprocess.run([ghdl, "-r", *flags, "capacity_tb", "--assert-level=error",
                    "--ieee-asserts=disable-at-0"], cwd=out, check=True)


if __name__ == "__main__":
    main()
