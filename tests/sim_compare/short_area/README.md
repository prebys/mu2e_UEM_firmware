# Short peak-area regression

This test drives four signed 16-bit ADC lanes per 4 ns clock into `sumarea_module` at raw threshold −500. It checks the exact height words and their write cycles against the v29.4 baseline. Each height word also identifies a stimulus quartet and lane. The stored coarse tick is the quartet's zero-based gate-relative index plus two.

For v29.5, the scoreboard sums signed stimulus words from the first fully below-threshold group up to the first fully above-threshold group. The release group is excluded. The lowest emitted height selects the area magnitude, maximum tick, and partial sum. Equal depths select the earlier height. The partial includes the selected group unless the height occurs on release. Each frame must contain all six words on consecutive write cycles.

| Test shape | Decoded width | Height word | Full signed sum | Signed sum through the reported peak group | Peak / begin / end (ns) |
|---|---:|---|---:|---:|---|
| Height at release | 4 ns | `400000170000FF60` | −7,904 | −7,904 | 92 / 88 / 92 |
| Height one clock before release | 8 ns | `400000170000F830` | −11,712 | −11,712 | 92 / 88 / 96 |
| Height at release | 8 ns | `400000180000FF60` | −12,416 | −12,416 | 96 / 88 / 96 |

Each pulse retains its original height word, including the reported lane and height at release. A 28 ns control checks the aligned wide-path sums, −321,904 full and −267,000 partial. A subsequent short pulse exercises prior-event state both within the same gate and across gates. The expanded suite sweeps three through seven below-threshold samples across all start lanes, tests equality at entrance and release, and moves gate close across a pulse. It also tests deeper-first, deeper-later and equal minima in all four phases, all reported height lanes, nonzero low transport bits, mixed signs, a rail plateau with a full sum of −2³¹, and reset after the first word of a pending frame.

The historical mode checks the zero integral words and the maximum of 4 ns or the prior control's 140 ns for those three short cases. The experimental mode checks all ten original fixtures against the exact `d219691` writes, including the older wide-path integrals.

Run with a fresh output directory. Set `GHDL` or `NVC` to the corresponding executable as needed, or put the Vivado release's executables on PATH.

```sh
python3 tests/sim_compare/short_area/run.py ghdl vivado_project/src/hdl /tmp/short-area-ghdl
python3 tests/sim_compare/short_area/run.py nvc  vivado_project/src/hdl /tmp/short-area-nvc
python3 tests/sim_compare/short_area/run.py xsim vivado_project/src/hdl /tmp/short-area-xsim
cmp /tmp/short-area-ghdl/trace.csv /tmp/short-area-xsim/trace.csv
python3 tests/sim_compare/short_area/run.py ghdl "$legacy_hdl" /tmp/short-area-legacy --legacy
python3 tests/sim_compare/short_area/run.py ghdl "$experimental_hdl" /tmp/short-area-experimental --experimental
```

Set `legacy_hdl` to the `vivado_project/src/hdl` directory of a v29.4 or earlier checkout and `experimental_hdl` to that directory at `d219691`. Each output directory contains the numeric stimulus, complete FIFO trace, six-word records, source hashes, and simulator transcript. The expanded candidate stimuli and trace are in `expanded/`.
