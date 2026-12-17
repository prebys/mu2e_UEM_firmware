"""Cross-check tb_serial_adc SYNC edges against the unmasked XSim GTX trace."""
import sys
from pathlib import Path
from typing import NamedTuple

PERIOD = 4000  # ps
HALF = PERIOD // 2


class Sample(NamedTuple):
    status: int
    disp: int
    nit: int
    k: int
    data: int

    def commas(self):
        return self.k == 0xffff and self.data == int("bc" * 16, 16) and not self.nit

    def marker(self):
        return any(self.k & (1 << i) and (self.data >> (8 * i)) & 255 == 0x1c
                   for i in range(16))


def require(ok, message):
    if not ok:
        raise SystemExit("FAIL CGS: " + message)


def check(path):
    samples, edges = {}, []
    passed = False
    for line in path.read_text().splitlines():
        if line.startswith("Note: SYNC_PIN "):
            _, _, t, level = line.split()
            require(level == ("'1'" if len(edges) % 2 else "'0'"), line)
            edges.append(int(t))
        elif line.startswith("Note: TRACE "):
            fields = line.split()
            t = int(fields[2])
            require(not samples or (t - PERIOD in samples and t not in samples), line)
            samples[t] = Sample(*(int(fields[i], 16) for i in (3, 9, 10, 11, 12)))
        elif line.startswith("Note: PASS tb_serial_adc "):
            passed = True
    require(passed and samples and len(edges) == 8, "expected PASS and four SYNC pulses")
    require(edges[4] - edges[3] == 1024 * PERIOD, "wrong missing-ILAS timeout")

    # Input at the preceding falling edge is sampled by the FSM at the
    # rising edge. Enable and SYNC outputs then change on that rising edge.
    for i, label in enumerate(("cold", "no ILAS", "ILAS retry", "lane 2 fault")):
        low, high = edges[2*i:2*i+2]
        end = edges[2*i+2] if i < 3 else max(samples) + HALF
        require(low < high < end, label + " edge order")
        disabled = [t for t in range(low + HALF, high, PERIOD)
                    if samples[t - PERIOD].status == 0xd and samples[t].status == 0xc]
        require(len(disabled) == (2 if i == 3 else 1), label + " alignment attempts")
        for off in disabled:
            require(samples[off - PERIOD].commas(), f"{label} froze before all lanes had K")
        if i == 3:
            # All 64 decision words must be legal K characters, with
            # lane 2 alone injecting running disparity violations.
            start = disabled[0] + 32 * PERIOD
            for t in range(start, start + 64 * PERIOD, PERIOD):
                s = samples[t]
                require(s.status == 0xc and s.commas() and s.disp & 0xf00 and
                        not (s.disp & ~0xf00), f"bad lane 2 control at {t} ps")
            require(samples[start + 65 * PERIOD].status == 0xd, "no alignment retry")

        first = disabled[-1] + 32 * PERIOD
        settling = range(disabled[-1], first, PERIOD)
        for t in settling:
            s = samples[t]
            require(s.status == 0xc and s.commas(), f"{label} lost K during settling at {t} ps")
        verify = list(range(first, high, PERIOD))
        require(1 <= len(verify) <= 64 and verify[-1] + HALF == high, label + " settling")
        for t in verify:
            s = samples[t]
            require((s.status == 0xc and s.commas() and not s.disp) == (t == verify[-1]),
                    f"{label} SYNC decision at {t} ps")
        after = range(high + HALF, end, PERIOD)
        require(len(after) >= 128, label + " truncated trace")
        for t in after:
            s = samples[t]
            require(s.status == 0xc and not s.disp and not s.nit,
                    f"{label} status or decoder error after release at {t} ps")
        marker = next((t for t in after if samples[t].marker()), None)
        require((marker is None) == (i == 1), label + " unexpected /R/ sequence")
        flagged = sum(bool(samples[t].disp) for t in settling)
        print(f"{label}: alignment off {disabled[-1]-HALF} ps, {flagged}/32 clocks flagged, "
              f"SYNC high {high} ps, first /R/ {marker}, {len(after)} clean clocks after release")
    print("PASS check_cgs settling, clean K, lane 2 rejection, retry and post-release flags")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
