# Portable peak and area trace

This bench drives 256 acquisition clocks of signed, four-lane sample data into the production `sumarea_module`. It logs the clock index, write kind and complete hexadecimal FIFO word for every height and area write from tick 8 onward. The clock stops after the last input. A successful run requires the completion marker, known output strobes and an exact ordered match to the expected trace. The bench and the two input design units compile as VHDL-93.

The expected data starts with the one-pulse values and latencies frozen in `tests/baseline/framing/area_tb.vhd`. The second accepted triangle is twice the amplitude and 56 clocks later in the same gate. The third repeats that doubled pulse 25 clocks into a newly opened gate after changing the threshold to −16000. The scoreboard scales the signed heights and areas and shifts the timestamps relative to the gate opening. A pulse exactly at the original −8000 threshold, an isolated below-threshold sample, a triangle outside the acquisition gate, and a pulse above the second threshold must produce no additional writes. This checks the prior digital behavior, including its chosen height sample.

From the repository root, select a directory containing the staged `TextUtil.vhd` and `sumarea_module.vhd`. Supply a fresh output directory whose parent exists. Put `xvhdl`, `xelab` and `xsim` from the chosen release on PATH or set GHDL to an executable path for the GHDL run.

```sh
tests/sim_compare/portable/run.sh ghdl "$HDL_DIR" /tmp/area-ghdl
tests/sim_compare/portable/run.sh xsim "$HDL_DIR" /tmp/area-xsim
cmp /tmp/area-ghdl/trace.csv /tmp/area-xsim/trace.csv
```

Use the same bench, scorer and stimulus with any additional release. Each run writes the simulator version, source digests, logs and `trace.csv`. The expected trace contains 3 height and 18 area writes. Compare its 21 records byte for byte, including the cycle column. The area trace covers the acquisition block's FIFO write interface. The DUT uses a single clock in this test.
