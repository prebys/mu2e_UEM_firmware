# Historical UEM v28 simulation comparison

Use migration commit `5b920f6` to run the frozen trigger, framing and peak-area comparisons on this page. Their DUT interfaces and expected behavior predate v29.12. The current firmware suites are under `tests/sim_trigger`, `tests/sim_raw_readout`, `tests/sim_udp`, `tests/sim_recycled` and `tests/sim_link`. The crate-tested pipelined Recycled v2 overlay also has its own preserved test vectors and assertions.

These benches measure trigger recognition, the handoff to event framing, and the peak and area words sent to readout. Run them against a staged candidate in a fresh output directory. All comparisons with a previous run consume saved files.

## Reproduce the GHDL comparison

From the 2025.2 migration checkout, use Python with the project decoder's dependencies and a GHDL executable. Set `MANIFEST` to the accepted build's `inputs.tsv` and `REFERENCE` to the saved regression `results.json` with its trigger and framing logs.

```sh
python3 tests/sim_compare/ghdl_compare.py "$OUT/ghdl" \
    --candidate-manifest "$MANIFEST" --reference "$REFERENCE" --ghdl "$GHDL"
HDL="$OUT/ghdl/candidate/vivado_project/src/hdl"
tests/sim_compare/portable/run.sh ghdl "$HDL" "$OUT/area-rtl"
GHDL="$GHDL" tests/sim_compare/ghdl-netlist.sh "$HDL" "$OUT/synth"
cmp "$OUT/area-rtl/trace.csv" "$OUT/synth/area/trace.csv"
```

Export `GHDL` if the executable is outside PATH. The comparison recreates the migration inputs, verifies the complete build manifest, and saves the candidate and reference observations in `ghdl/results.json`. It compares the actual clock phases, trigger completions, header counts, trailer counts and readout strobes. Its framing test checks each little-endian word against expected data derived from a frozen UEM capture and saves the output as `ghdl/event-replay/event.bin`. The GHDL netlist replay synthesizes two logic blocks and runs their functional scoreboards.

## Compare runs

| Observable | Comparison |
| --- | --- |
| Trigger and readout handoff | Compare each phase and period, source completions, first completion time, emitted headers, trailers and strobes. A phase test passes when its observed readout count equals the frozen expectation, which can be zero. |
| Event framing | Compare event mode, word count and SHA-256 of `event.bin` between runs with the same stimulus. Use `cmp` on retained binaries to locate a first differing byte. |
| Peak height and area | Compare `trace.csv` directly. Each record contains the acquisition clock index, output kind, and full 64-bit height or 32-bit area word. |
| Generated FIFOs | Compare the per-core capacity, cold and occupied reset recovery delays, read word count, and ordered data hash in the FIFO runner's `results.json`. |

## NVC

NVC 1.23.1 runs the portable bench in VHDL-93 and the trigger and framing benches in VHDL-2008. Point `STAGE` to the staged candidate directory containing `inputs.tsv` and `src/hdl`. The runner verifies the HDL hashes in that manifest and uses the same scenario matrix as XSim.

```sh
python3 tests/sim_compare/run_nvc.py "$STAGE" "$OUT/nvc" --nvc "$NVC"
cmp "$OUT/nvc/portable/trace.csv" "$OUT/area-rtl/trace.csv"
cmp "$OUT/nvc/rtl/event_single.bin" "$OUT/ghdl/event-replay/event.bin"
```

Set `NVC` to the executable path or omit `--nvc "$NVC"` to use `nvc` on PATH. The runner saves the observed readout counts and first completion times in `results.json`. Its `rtl/event_single.bin` contains two one-subevent events and `rtl/event_multi.bin` contains one two-subevent event. Both modes check every word against the capture-derived expectation and run the project decoder.

### Reproduce the subevent-count register test

The fixed NVC two-subevent test supplies the requested count at elaboration. The following bench drives the input from zero to one during reset, checks it before reset release, then requests the same event. Run it in a new directory after the NVC suite.

```sh
mkdir "$OUT/runtime-submax"
patch -o "$OUT/runtime-submax/event_tb.vhd" tests/baseline/framing/event_tb.vhd \
    tests/sim_compare/runtime_submax.patch
cp "$OUT/nvc/rtl/payload.hex" "$OUT/runtime-submax/"
cd "$OUT/runtime-submax"
nvc --std=2008 -a "$STAGE/src/hdl/event_module.vhd" event_tb.vhd
nvc --std=2008 -e event_tb -r --exit-severity=error event_tb
```

To repeat in XSim, use the same `event_tb.vhd` and `payload.hex` in a second fresh directory. Run `xvhdl --2008 "$STAGE/src/hdl/event_module.vhd" event_tb.vhd`, then `xelab --timeprecision_vhdl 1fs work.event_tb -s dynamic_max` and `xsim dynamic_max -runall`. Inspect the assertion log and compare `event.hex` from each run. The retained candidate times out at 100 µs on both engines. The first 1,961 words match the golden two-subevent sequence. Word 1,962 is the event-end marker `FCFCFCFC` where a new subevent header `FFFFFF00` is expected.

## XSim

The [portable VHDL-93 bench](portable/README.md) is the common peak/area test for simulators with different levels of VHDL support. The [generated FIFO bench](fifo/README.md) needs the wrappers and simulation libraries from the release that generated the IP.

The full trigger and framing XSim adapter requires VHDL-2008. From a checkout with the scoreboards and Python decoder available, put the candidate release's `xvhdl`, `xelab` and `xsim` on PATH and run the following commands. `STAGE` is the existing candidate project containing `inputs.tsv`, `src/hdl` and the generated IP.

```sh
tests/sim_compare/portable/run.sh xsim "$STAGE/src/hdl" "$OUT/area-xsim"
python3 tests/sim_compare/run_xsim.py "$STAGE" "$OUT/xsim-rtl"
python3 tests/sim_compare/fifo/run.py "$STAGE/src/ip" "$VIVADO_ROOT" "$OUT/xsim-fifo"
```

The RTL adapter saves compile, elaboration and simulation logs. It requires an explicit end-of-scoreboard marker per case. For event cases it also runs the production decoder and saves a binary payload and digest. Functional simulations exercise the selected clocks and stimuli. Board behavior and post-route delays need separate measurements.
