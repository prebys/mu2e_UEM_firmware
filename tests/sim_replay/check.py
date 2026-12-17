"""Check signed measurements and emission edges against the frozen pipelined detector."""

import json
from pathlib import Path

assert __debug__
expected = json.loads(Path("expected.json").read_text())
heights = [[] for _ in range(5)]
areas = [[] for _ in range(5)]


def signed(x, n):
    return (x + (1 << (n - 1))) % (1 << n) - (1 << (n - 1))


for row in Path("observed.txt").read_text().splitlines():
    sel, t, h, a = row.split()
    j = int(sel)
    if h != "-":
        word = int(h, 16)
        tick = ((word >> 32) & 0xFFFFFFF) | ((word >> 16) & 15) << 28
        heights[j].append([4 * (tick - 2) + ((word >> 60) & 3), signed(word, 16), int(t)])
    if a != "-":
        marker, f, p, m, b, e = [int(a[i : i + 8], 16) for i in range(0, 48, 8)]
        assert marker >> 16 == 0x1111
        areas[j].append(
            [(b - 2) * 4, (e - 2) * 4, (m - 2) * 4, signed(marker, 16), signed(f, 32), signed(p, 32), int(t)]
        )
for j, case in enumerate(expected):
    # The area record retains the minimum group, the height also retains its lane.
    ref = [a[:2] + [a[2] // 4 * 4] + a[3:] for a in case["areas"]]
    assert heights[j] == case["heights"], (heights[j], case["heights"])
    assert areas[j] == ref, (areas[j], ref)
    print(
        "PASS",
        case["group"],
        case["key"],
        len(heights[j]),
        "heights,",
        len(areas[j]),
        "areas including write clocks",
    )
assert not heights[4] and not areas[4]
