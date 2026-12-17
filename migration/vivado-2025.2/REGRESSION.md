# UEM v29.12 candidate regression

Run [build.py](build.py) for every candidate. It stages the frozen inputs, runs the offline checks, attempts implementation even after simulation failures, and checks the generated FIFO models and routed evidence. The launcher's existing IP, routing, DRC, monitor and timing gates still apply. `--prepare-only` stages inputs only. No step programs a device.

## Commands

Use Python 3.10+, Git, Bash and GHDL with VHDL-2008 support. Set `GHDL` to an absolute executable if needed. For a build, add Vivado 2025.2 with Kintex-7 support, XSim and updatemem. Set `VIVADO` to the release's `bin/vivado` if needed. Run from the repository root. Each output path must be new and outside a Git checkout.

```sh
flow=migration/vivado-2025.2
work=$(mktemp -d /var/tmp/uem-v29.12.XXXXXXXX)

# Standard candidate, including the full offline suite
python3 -B "$flow/build.py" --retain-jesd --retarget-pcs-clock --trim-unused-amc-tx "$work/candidate"

# Independent local checks, no Vivado invocation
python3 -B "$flow/regression.py" offline --quick "$work/quick"
python3 -B "$flow/regression.py" offline "$work/full"

# Read an existing build.py output or an evidence bundle with delivered/inputs
archive="$HOME/.local/share/uem-builds/extmon/2025.2/v29.12-e5362db-qHnIVEsr"
python3 -B "$flow/regression.py" reports "$archive" "$work/archived"

# Test the regression code itself with synthetic faults
python3 -B -m unittest discover -s "$flow" -v
```

Each command stands alone. Capture its exit status. The standard build writes `candidate/regression/results.json`. The other regression commands write `results.json` directly in their output. A failure takes precedence over a missing tool.

| Exit | Result | Meaning |
| --- | --- | --- |
| 1 | FAIL | A check failed. Qualification is BLOCKED. Preserve diagnostics, including any image. |
| 77 | INCOMPLETE | No observed failure, but at least one required tool, model or report was unavailable. |
| 0 | PASS | Selected checks passed. Only a full new candidate can receive AUTOMATED_PASS. Offline or archived checks alone leave qualification NOT_EVALUATED. |

Each check records PASS, FAIL, UNAVAILABLE or SKIP. SKIP identifies work outside the selected scope. An unfinished run is IN_PROGRESS. Treat a missing or unfinished result as incomplete. Keep each result with its logs and build tree. The receipt records UTC times, arguments, Git revision, local changes, test and recipe hashes, source manifest, tool versions and, for builds, effective input and report hashes. The candidate bitfile digest must match both product receipts. Archive review reads the archived checkout, effective settings and Vivado version separately from the current checker. It never imports a prior simulation pass into a new qualification.

## What runs

| Check | Evidence and limits |
| --- | --- |
| Source and settings | Verify the 72 direct inputs against [inputs.tsv](inputs.tsv). Check staged bytes including effective constraints and preserved original XCIs. [test_candidate.py](test_candidate.py) checks the selection, retained JESD checkpoint and upgrade auditor with negative controls. |
| Trigger, readout, settings | [sim_trigger](../../tests/sim_trigger/run.sh) includes legacy controls and the acknowledged handoff at eight phases. [sim_raw_readout](../../tests/sim_raw_readout/run.sh) checks RAW1 and RAW4 formatting, clipping and stalls. [sim_settings](../../tests/sim_settings/run.sh) checks register changes, arbitration and resets. |
| Peak and area | [sim_recycled](../../tests/sim_recycled/run.py) with `--pipelined-v2` uses 28 directed gates from the v29.12 pipeline kit, hand-selected minima and independently summed windows. Cases include ties, signed values, threshold changes, clipped and merged windows, both banks, cancel, long timestamps and a slow ramp. The full suite repeats these on the GHDL-synthesized detector and area serializer with modeled queues. |
| Software recovery | [sim_recovery](../../tests/sim_recovery/run.sh) interrupts a partial packet with a register reset and retriggers after 20 or 200 ns. It checks discard, committed words and recovery across eight phases. One-tick gates isolate reset from the legacy pulse-shape fixture. |
| Framing and FIFO pins | [sim_link](../../tests/sim_link/run.py) with `--pipelined-v2 --observe-fifo` runs external and FE trigger sequences through the FMC and Ethernet interfaces. It compares complete event words, GMII frames, IP and UDP checksums and FCS. Eight GMII offsets run from 0.5 to 7.5 ns in 1 ns steps. The quick run uses 0.5 and 4.5 ns and skips [sim_udp](../../tests/sim_udp/run.sh) saturation, rollback, descriptor and wrap stress. |
| Generated models | XSim runs the existing [three-core FIFO scoreboard](../../tests/sim_compare/fifo/README.md) on both behavioral wrappers and synthesized functional netlists. The XCI hashes must match this build's IP audit. Missing generated models or simulator binaries leave the candidate incomplete. |
| Implementation | [Report checks](regression_reports.py) cover actual synthesis generics, top and part, setup, hold, pulse width, clock periods, routing, GTX inventory, DRC errors and critical warnings, audited IP and live FIFO settings, scoped ELF and placed MMI. Fresh updatemem reapplication compares all configuration bytes in a separate image. Archive review checks the saved comparison against the actual payload, MMI and pinned ELF. |

The original detector and link expectations use the earlier area algorithm. They remain available unchanged by default or via `--recycled-v2` for link. The opt-in pipeline cases reproduce the preserved `pipelined_v2_timing/fifo.py` and `link.sh` oracles. The area covers the union of ten-quartet windows beginning two quartets before each peak, clipped to the gate. [tests/baseline](../../tests/baseline/README.md) and the older [comparison flow](../../tests/sim_compare/README.md) include v28 or legacy XPR checks. The new workflow reuses applicable contracts and the FIFO scoreboard. A historical phase-loss comparison cannot qualify the acknowledged path.

## Independent FIFO gate

The candidate sets `experimental_gate_ack=true` and `use_recycled_v2=true`. [fmc228_interface](../../vivado_project/src/hdl/fmc228_interface.vhd) sends each channel the ADC write clock and GBE stream read clock. [recycled_peak](../../vivado_project/src/hdl/recycled_peak.vhd) registers a reset on the first sample or a clear. [peakfinding](../../vivado_project/src/hdl/peakfinding.vhd) fans it out to one height FIFO and [both area banks](../../vivado_project/src/hdl/recycled_area_fifo.vhd). All twelve instances are [peakhigh_fifo](../../vivado_project/src/ip/peakhigh_fifo/peakhigh_fifo.xci). The legacy `sumarea_fifo` is inactive on this path.

The selected core uses the native standard independent-clock block RAM configuration, asynchronous reset with synchronization enabled, two stages, FULL reset value 1 and safety circuit disabled. The source XCI is 13.1. The regression checks the effective 13.2 properties and the routed ADC and PCS periods of 4 and 8 ns. The nominal frequency fields in the XCI do not establish the connected periods.

| Rule from [AMD PG057 v13.2](https://docs.amd.com/api/khub/documents/Ds0JjAYlvIFpRMxJMOrbRw/content#page=127) | Checker interpretation |
| --- | --- |
| Pages 130–131, FULL reset value 1 | Require at least one complete slower period, 8 ns, with both clocks active. A 4 ns pulse fails even when a read edge happens to sample it. |
| Page 127, phase sensitivity | Report the recommended maximum of three and the synchronizer depth, here 24 ns. Falling short of this recommendation alone is advisory. |
| Page 129, asynchronous reset spacing | Require 48 ns between release and the next assertion. |
| Figure 3-30, without safety circuit | Conservatively require both enables low throughout reset and for 30 slower periods, 240 ns after release. Report write and read violations separately. Page 131 describes approximate FULL deassertion. Observed flag latency alone cannot establish the whole access window. |

The [observer](../../tests/sim_link/fifo_observer.vhd) wraps the existing ideal queue at its actual component boundary. [Controls](../../tests/sim_link/fifo_controls_tb.vhd) exercise a short pulse overlapping a read edge, valid boundary and longer pulses, and early enables. [The checker](regression_fifo.py) requires startup and four gate resets on each FIFO in each run, plus read and write activity on all banks in the long FE gate. `fifo-pins.tsv` records run, gate, instance, start, release, width, gap, clock edges, first enable offsets from release, blocked writes and violations. Times are in ps. Gate 0 is startup. FE gate 3 is zero-length and gate 4 restarts with a one-tick gate.

The separate `recovery-pins.tsv` uses the same units. Runs are named by retrigger delay in ns and clock phase in ps. The four indices denote startup, ordinary gate, software clear and rearm. The gap check uses actual pin times, including bus and trigger latency.

The [legacy clear bench](../../tests/sim_timing/fifo_clear_tb.vhd) checks a single-cycle ordinary pulse on `sumarea_module`. The [standalone vendor bench](../../tests/sim_compare/fifo/fifo_tb.sv) holds reset over 32 read edges at an 8.5 ns period and probes readiness via FULL. Its data-order and latency checks cannot validate the reset driven by this RTL. The ideal queue omits vendor reset latency, flag synchronization and metastability. A byte-exact packet comparison can therefore pass alongside a reset failure.

Before release, review the reported unconstrained endpoints, missing clock and I/O delays, CDC findings, DRC warnings and IP deltas. Confirm real startup, monitor execution, link lock, phase behavior, acquisition and recovery on the identified image under a separate bench procedure. Automated results alone cannot establish those properties.

## First observations on the pinned inputs

**New local simulations, migration base `0b4b925`, firmware `e5362db`.** GHDL 5.0.1 reproduced 4 ns ordinary and rearm pulses on heights and both area banks. In the eight-phase link sweep 276 of 672 such pulses contained no rising read edge. Startup was 12 ns and zero-gate clear was 16 ns. Both met the minimum and lacked the recommended phase margin. The earliest link write enable was 112 ns after release, and a zero-gate read enable arrived at 161.5 ns. Software recovery held clear for 4,024 ns. The 20 ns retrigger left a 36 ns gap on all twelve FIFOs at all eight phases. The 200 ns control left 216 ns. Both sequences still produced a 4 ns rearm pulse. These pin failures block qualification even though the packet scoreboards passed.

**Archived Vivado 2025.2 build 6299465.** The archive in the example has bitfile SHA-256 `7a0f0261b0502c619894911da34864976a997fb60236b2d601bc019c29de999d`. Its final setup, hold and pulse-width slacks were +0.011, +0.032 and +0.125 ns. All 50,920 routable nets were routed. The final DRC reported 29 warnings with a rule limit and no errors or critical warnings. Review remains open for 3,323 critical CDC findings, two missing clocks, one unconstrained internal endpoint and missing I/O delays. The archived monitor comparison matched 8,765,240 configuration bytes. No fresh Vivado implementation, XSim or device run was available for the local regression.
