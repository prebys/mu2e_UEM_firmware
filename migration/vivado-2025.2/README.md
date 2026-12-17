# UEM v29.12 on Vivado 2025.2

This recipe builds a diagnostic buffered FIFO recovery variant of pipelined v29.12 for `xc7k420tffg1156-2`, top `top_fmc228_pcie`. The firmware baseline is `e5362db6a707fbeefb0d4760bc0c664f1f49e427` from the qualified pipeline bundle. The detector overlaps reset with sample processing. Three 64-word queues per channel hold early heights and serialized areas while the vendor FIFOs recover. The reader retains a pending request until the final stored word and detector tail have cleared. The manifest pins this RTL, and archived checks use the manifest committed at the recorded checkout. The candidate keeps `experimental_gate_ack=true` and `use_recycled_v2=true` with diagnostic build ID `6b24341b`. The earlier reset-only variant reports `6b242f8b` and the reference reports `6b22cb85`. The scoped monitor ELF is the same file. Use the bitfile SHA-256 to distinguish toolchain builds.

The checkout also includes the v29.14 input-4 replay sources. This build recipe leaves `use_sample_replay` at its default of `false`. The offline tests exercise both the bypass and replay paths, including the upload utility, all 8,192 addresses and cross-slot joins. A passing simulation does not qualify a replay image for station use.

## Run

Use Python 3.10+, Git, Bash, GHDL and Vivado 2025.2 with licensed Kintex-7 support, XSim and updatemem. Set `GHDL` and `VIVADO` to absolute executable paths if needed. Run from the repository root and choose a fresh output directory outside any checkout.

```sh
python3 migration/vivado-2025.2/build.py --retain-jesd \
    --retarget-pcs-clock --trim-unused-amc-tx /var/tmp/uem-v29.12-2025.2
```

Every normal launch runs the [candidate regression](#candidate-regression). Check `regression/results.json` and the process exit status before using an image. **Qualification requires a complete new run, including both generated FIFO models and routed reports.** Compilation can still produce a diagnostic image. Running the staged Tcl alone omits the regression.

Use `--prepare-only` to verify and stage the same source inputs without invoking Vivado. The retained mode uses the original UEM JESD v3.1 checkpoint because the current JESD catalog does not support this 7-series part. The other five IPs are managed by 2025.2.

`--retarget-pcs-clock` translates four pin references in the staged XDC to the corresponding 125 MHz MMCM output in PCS/PMA 17.0. The clock periods and exceptions are the same. `--trim-unused-amc-tx` reproduces 2016.2's removal of eight undriven AMC TX outputs. It verifies each port is attached only to a permanently disabled output buffer before trimming. If routed setup slack is negative, one physical optimization pass runs under the same constraints.

The retained core has Git tree `397bef7d5389aefbbeaadca0658daf00e1f2c82e`. Its out-of-context DCP identifies Vivado 2016.2 build 1577090, the UEM part and top `jesd204_phy_1`. Its SHA-256 is `55feccba3f565d912c8daf51c7ff36f6a09425a689cda522e7268cda18b1b186`. The launcher inventories each retained file. Prior Vivado 2025.2 builds accepted this DCP for both JESD instances.

## Candidate regression

[regression.py](regression.py) runs the same checks separately with `offline [--quick] OUTPUT` or `reports EXISTING_BUILD OUTPUT`. Each takes a new output directory outside a checkout and writes `results.json`. The normal [build.py](build.py) invocation above puts it in the build's `regression/` directory. The receipt records the checkout, test and input hashes, launch options, tool versions and available bitfile SHA-256. Archived evidence is labeled separately.

| Exit | Meaning |
| --- | --- |
| 1 | A FAIL blocks qualification, including when tools are missing. Simulation failures still allow diagnostic compilation. |
| 77 | INCOMPLETE. Required tools, models or evidence are UNAVAILABLE. |
| 0 | Selected checks passed. Only a complete new candidate can receive AUTOMATED_PASS. Offline and archived subsets leave qualification NOT_EVALUATED. |

SKIP means outside the selected scope. Treat a missing receipt or IN_PROGRESS as incomplete. Review CDC, timing coverage, DRC warnings and IP changes separately. Monitor boot, link lock and actual acquisition require device evidence.

* [Offline simulations](regression_sims.py) cover acknowledged triggers, settings, RAW1/RAW4, packet recovery, UDP stress and byte-exact framing at eight clock offsets. The quick subset uses two link phases and omits UDP stress and GHDL synthesis. The [detector](../../tests/sim_recycled/run.py) and [link](../../tests/sim_link/run.py) select `--pipelined-v2` for the v29.12 area algorithm. Its oracle merges clipped ten-quartet windows starting two quartets before each peak. Earlier scoreboards remain available for their matching revisions.
* [FIFO checks](regression_fifo.py) observe the actual height FIFO and both area banks on all four channels with ideal queues. At 4 ns write and 8 ns read periods, the selected synchronized asynchronous reset with FULL reset value 1 and safety disabled requires at least 8 ns asserted and 48 ns between pulses. The 24 ns phase recommendation is advisory. The checker conservatively excludes both enables until 240 ns after release, separately from width and spacing. See [AMD PG057, pp. 127–131](https://docs.amd.com/api/khub/documents/Ds0JjAYlvIFpRMxJMOrbRw/content#page=127). The [controls](../../tests/sim_link/fifo_controls_tb.vhd) include a 4 ns pulse that overlaps a read edge. `fifo-pins.tsv` and `recovery-pins.tsv` report times in ps and first enables relative to release.
* [Early peak benchmark](../../tests/sim_recycled/overlap.py) runs in both offline modes and every candidate. It checks the first eligible sample, all four lanes, a gate-end cut, both area banks and quiet rearm at eight read phases. It checks exact detector ticks (first height at 22, clipped area at 28) and returned words independently of physical write timing. The dense case has 33 distinct heights and four areas. Model FULL for 20, 24, 72, 80 and 272 ns after release with ordinary gates and 4 or 36 ns from clear to the first sample. Each physical write must wait until both FULL and the 240 ns guard clear. The suite also checks the first read, 39 reset-spacing combinations, and [capacity](../../tests/sim_recycled/capacity_tb.vhd) with synthetic producers. At 16,383 writes per bank, expect 16,383 heights and 10,922 complete six-word areas even with an oversized request. The 64-entry queues cover bounded recovery. A longer stall that exhausts a queue fails simulation.
* XSim runs the [FIFO scoreboard](../../tests/sim_compare/fifo/README.md) on generated behavioral and synthesized models, bound by XCI digest to the build audit. It exercises a 24 ns pulse and rapid rearm under the actual clock periods in addition to the long-reset control. This standalone test complements the pin observations on the application RTL. [Routed checks](regression_reports.py) verify the implementation evidence described below. They compare configuration bytes after reapplying the ELF to a separate image, or verify the saved comparison during archive review.

## Build inputs and effective settings

[inputs.tsv](inputs.tsv) supplies the role, VHDL library, path relative to `vivado_project/src`, and SHA-256 for each direct input. The fresh project reads the staged copies. The 61 enabled VHDL files use `hep337dev` (59), `common` (TextUtil) and `xil_defaultlib` (top). The manifest includes both selected COE paths, the four XDCs from `constraints/imports` in project order, and the single implementation-scoped `monitor_amc502_fmc228.elf`. The three disabled VHDLs and five unscoped ELF alternatives belong to the legacy project. ELF scope is `microblaze_mcs_0`, cell `U0/microblaze_I`.

| UEM customization | Legacy core | Configuration required at the target |
| --- | --- | --- |
| gig_ethernet_pcs_pma_0 | gig_ethernet_pcs_pma 15.2 | AMC lane 0, 1000BASE-X, transceiver, 125 MHz refclk, shared logic in core, TXOUTCLK RX GMII source, autonegotiation and management disabled |
| jesd204_phy_1 | jesd204_phy 3.1 | Two instances, each four GTXE2 lanes, 10 Gb/s, 250 MHz refclk/core clock, 100 MHz DRP clock, PLL selections 3 |
| microblaze_mcs_0 | microblaze_mcs 3.0 | 100 MHz, little-endian monitor, 128 KiB, I/O bus, 115200 baud 8-bit UART with TX/RX |
| fifo_generator_0 | fifo_generator 13.1 | 64 × 1024 write, 32 × 2048 read |
| peakhigh_fifo | fifo_generator 13.1 | 64 × 16384 write, 32 × 32768 read |
| sumarea_fifo | fifo_generator 13.1 | 32 × 65536 write and read |

All three FIFOs use native independent-clock block RAM, standard FIFO mode, asynchronous reset and valid flags. The launcher explicitly keeps the reset safety circuit disabled, matching the 2016.2 XCI settings across the FIFO Generator upgrade. The pinned v29.12 VHDL selects clock sources, reset sequencing, trigger/CDC behavior, event framing and stream order. The four top-level XDCs carry the board pins and clock/exception commands. IP-generated constraints are additional inputs to implementation.

The Tcl selects the 2025.2 `Flow_PerfOptimized_high` synthesis and default implementation strategies, retains the legacy synthesis options where the new run exposes them, and reports the actual run properties. The original XPR referenced `single_thread_param.tcl` before synthesis, optimization and bitstream writing. That file is absent. The new project omits those hooks. One job at a time limits run concurrency. The historical hooks' effects and strategy differences require review against the run logs.

## Evidence from an actual vendor run

- `reports/files.tsv` records actual file types, libraries and usage. The Tcl checks the part, top, selected constraints, ELF association and direct IP set. The source and constraint compile-order reports include vendor-generated files.
- `reports/original/` preserves the six input XCIs. For each managed core the Tcl invokes the catalog upgrade when required, reacquires the IP object and records its current `IP_FILE`, `IPDEF`, lock state and `CONFIG.*`. The IP status, per-IP upgrade logs and license report capture catalog and checkout issues. The native path regenerates output products with the synthesis cache disabled. [AMD UG896 on upgrading IP by name](https://docs.amd.com/r/2025.2-English/ug896-vivado-ip/Upgrading-IP-using-a-Tcl-Command)
- [audit_ip.py](audit_ip.py) reads each new XCI named by Vivado. It checks its native 2025.2 identity and part, every old user-set component parameter and the frozen interface properties, FIFO synchronizers/reset behavior, JESD mode and monitor timer/interrupt settings against both the new serialization and live properties. `ip-comparison.json` lists added, removed and changed component parameters for review, including changes to defaults. It compares upgraded port names, directions and vector bounds to the actual UEM VHDL declarations. Extra outputs are recorded for review. Incompatible ports or required values stop the run. A retained JESD is checked by archived identity and DCP hash.
- After route, the design must have nine GTXE2 channels, complete routing, and zero error/critical-warning DRCs. The output includes I/O, clocks, clock interaction, CDC, exception coverage, timing with unconstrained paths, methodology, DRC and hierarchical utilization. Negative setup, hold or pulse-width metrics fail the launcher. Review endpoint coverage, remaining warnings and all IP deltas before qualification.
- The generated `monitor.mmi` must map `mcs_imp/U0/microblaze_I` to placed, little-endian 128 KiB memory. After successful bitstream writing the launcher inventories XCI, DCP, MMI and bitstream digests, and records the image SHA-256 and timing metrics. The MMI proves a placement/address association. Confirmation of BRAM contents against the selected ELF and monitor execution remains part of qualification.

## Earlier v28 migration evidence

[FINDINGS.md](FINDINGS.md) describes the earlier v28-derived build and its simulation comparisons. Reproduce those runs from commit `5b920f6`. This v29.12 build uses the upstream RTL, including the upstream area and readout changes.

## Reference provenance

Matthew Jones's read-only ExtMonDAQ `AMC502_xaui_fmc228` build scripts and 2025.2 journals informed the explicit part/library selection, fresh IP products, scoped ELF and routed reports. The consulted backplane build uses a different top and two GT Wizard cores. A separate PCIe DMA design is also distinct from UEM. The reference PCS/PMA 17.0 customization selects RXOUTCLK and exposes an extra recovered-clock lock output. UEM requires TXOUTCLK. The reference MCS is v3.0, and the available JESD v4.0 XCIX identifies Vivado 2020.2. The checked-in recipe uses UEM files, settings and ELF exclusively.
