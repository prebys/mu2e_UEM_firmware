# Captured ADC peak-area regressions

These fixtures replay four ADC 3 windows from the live v29.4 triangle sweep.
Each input file contains all 512 captured groups, starting at gate tick zero.
Each line holds four signed 16-bit transport samples in chronological lane
order. The sample values retain the low nibbles. The [fixture manifest](fixtures.json)
identifies each original capture and its SHA-256, bitfile, gate serial, threshold,
matched analysis receipts and original on-wire record words.

| Gate | Captured region | v29.5 check |
| ---: | --- | --- |
| 19 | Wide threshold crossing with one height and one area | The height and area bounds agree with the capture. Both signed sums agree with the captured input. |
| 29 | Threshold crossing containing qualifying quartets without a peak record | The qualifying input still yields zero height and area writes. |
| 44 | Two heights in one area, with the earlier one deeper | Both height words remain exact. The area selects the deeper height and its tick. |
| 189 | Short release with zero integrals and a stale maximum | Full and partial are both −49,852 transport-word samples. The associated height lies on the release tick. |
| 189 | A separate crossing without a qualifying quartet | The input still yields zero height and area writes. |

The simulator drives the production peak module at its ADC input and checks
its two FIFO write interfaces. Both modes compare the exact height words
from the wire. Legacy mode also compares the original area words. In gate
189 the replay starts from reset, and the captured stale maximum comes from
outside the saved input. The legacy check reports both maximum values,
checks that the simulated maximum is outside its own interval and compares
the other five area words.

Corrected mode takes begin and end from the original record, converts their
stored ticks to raw group indices by subtracting two, and sums the signed
samples in independently calculated intervals. Full area includes groups
from entry through the group before release. Partial area includes groups
through the chosen height's quartet, clipped to the same last group. The
deepest emitted height within the area supplies its value and maximum tick,
with the earliest height selected on a tie. Wire comparisons leave the
original begin and end unchanged.

Every comparison uses a region surrounded by recorded samples. The bench
adds reset and quiet input before the gate and pads after the saved window
to flush the output. These tests establish behavior for the selected captured
regions. Physical crossing widths and timing relative to the generator were
unmeasured.

## Run the regressions

From the firmware repository root, use Python 3 and GHDL. Set `GHDL` to an
absolute executable path if it is outside `PATH`.

```sh
suite=tests/sim_compare/captured_area/run.py
legacy=$(mktemp -d)
git archive 3a0558b982fa56cc11a39be45317c1f04ddce7cb \
  vivado_project/src/hdl/TextUtil.vhd vivado_project/src/hdl/sumarea_module.vhd |
  tar -x -C "$legacy"

python3 "$suite" "$legacy/vivado_project/src/hdl" --legacy
python3 "$suite" vivado_project/src/hdl
```

The commands exit zero and print the observed FIFO words and source hashes.
An incorrect word, unexpected record or missing record fails the test.
