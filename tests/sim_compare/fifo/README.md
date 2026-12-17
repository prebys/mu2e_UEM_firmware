# Generated FIFO comparison

Run the same stimulus on the three UEM FIFO Generator simulations produced by a
Vivado build. Point the runner at an existing generated IP directory, the
matching installed Vivado release and a fresh output directory. It compiles
the generated simulation wrappers, binds the exact FIFO library named by each
wrapper in that release's XSim library map, and runs all three in one snapshot.

```sh
python3 tests/sim_compare/fifo/run.py \
  /path/to/candidate/src/ip /path/to/Vivado /path/to/new/fifo-run
```

The default uses the generated behavioral wrappers. Run again with
`--model synthesized` and a different output directory to simulate the
out-of-context synthesis functional netlists against XSim's UNISIM primitives.
The IP directories must contain their XCI and `sim/<core>.v` or
`sim/<core>.vhd` for the behavioral run, or `<core>_sim_netlist.v` or
`<core>_sim_netlist.vhdl` for the synthesized run. The runner records
source and compiled hashes. On the 2025.2 build host, the generated netlist
header contains an un-commented `RELEASE_TYPE=stable` between the host
and command comments. The runner comments that metadata line in its scratch copy.
The test uses only ports that UEM connects in both releases.
If a release lacks its matching simulator libraries, elaboration must succeed
with those libraries before interpreting the run. An XSim failure or a missing
end-of-test marker makes the runner fail. Output logs record the simulator
release, compiler arguments, diagnostics and scoreboard results.

| Core | Write width × nominal depth | Read width | Checked behavior |
| --- | --- | --- | --- |
| fifo_generator_0 | 64 × 1,024 | 32 | Upper 32 bits first, then lower 32 bits |
| peakhigh_fifo | 64 × 16,384 | 32 | Upper 32 bits first, then lower 32 bits |
| sumarea_fifo | 32 × 65,536 | 32 | One 32-bit output for each write |

Eight additional `peakhigh_fifo` instances exercise 4 ns write and 8 ns read periods at offsets from 500 to 7500 ps in 1000 ps steps. Each checks a 24 ns cold reset, reset of an occupied queue, and rearm with 48 ns between pulses. The first write enable rises 240 ns after release. The scoreboard rejects a lingering FULL, stale data, swapped halves, missing words or extra words. Inspect `recovery_wr_cycles_by_phase_ps` in `results.json` for the first write-clock observation of FULL low for each case. The runner requires all eight phase markers.

For the original long-reset control, the write clock period is 4 ns. The read clock has an 8.5 ns period and a
1.25 ns start offset. After an initial reset, each FIFO accepts 13 writes.
Reset is then asserted again while those words remain queued. The test checks
that empty reads produce no valid output, fills to the first full indication,
attempts three additional writes while full, drains the FIFO, and compares
every accepted word. A final 129 writes run concurrently with reads across
the address wrap, with stalls on both sides. The test verifies valid behavior
during read gaps and requires a final empty FIFO. It uses a two-millisecond
simulated-time watchdog.

Compare each core's row in `results.json`. The primary measurements are
the number of writes to full (`capacity`), valid read words (`words`) and
SHA-256 of the observed word sequence (`trace_sha256`). A separate Python
generator checks the complete sequence against `expected_sha256`. Digests
cover lowercase eight-digit hexadecimal words followed by LF, in read order.
The reported cold and occupied-reset ready delays count write-clock edges
from reset release to deassertion of full. A changed latency or capacity
is visible even if ordered data words remain correct. The original
`fifo-*.hex` traces support first-difference analysis.

The behavioral FIFO Generator warns that its independent-clock model omits
synchronization delays. The synthesized run exercises the synthesized logic
with functional primitive models and no timing annotation. Analog clock
crossings and in-crate FIFO reset behavior require physical measurements.
