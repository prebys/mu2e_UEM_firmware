# UEM v31.0.1 on Vivado 2025.2

The `--gtx` recipe on `main` selects build `6b24779d`. The 76 staged inputs match v31.0.0, including HDL, constraints, IP and monitor. The build ID and the [post-route optimization](build.tcl) changed. The selected image was used for RF-triggered acquisition on AMC502B. Its SHA-256 is `360d62f65482c8af0c5d97a1f436c75424e910afec275c2e389e024944ff73ea`. Keep v29.14 in the data headers.

For this image, the GTX pass increased setup margin from 6 ps to 152 ps on the same routed design. Final hold and pulse-width margins were 37 ps and 125 ps. All 54,195 routable nets completed. The worst setup path ran from ADC1 lane 0 to the training timer. Review clock crossings and timing coverage separately. The report still contains 3,165 critical CDC findings and an unconstrained I²C endpoint.

For the earlier build or its archived report checks, use the `v31.0.0` tag. The synthesis checker expects the ID of the selected recipe. Recheck each new route even if its inputs are identical.

## v31.0.0 baseline

The [v31.0.0 release](https://github.com/prebys/mu2e_UEM_firmware/releases/tag/v31.0.0) packages the bench-tested v29.14 image without recompiling it. Use v29.14 when comparing hardware readback and captured data.

This build combines 16-block input 4 replay (`beacf09`), buffered FIFO recovery and its checks (`22da7de`), and the native GTX receiver with clean-word startup (`72f4a5c`, `4ab6e19`). The pipeline base is `e5362db`. The part is `xc7k420tffg1156-2`, the top is `top_fmc228_pcie` and the monitor remains version 1.05. The combined image reports build `6b24379d`, firmware `001d000e`, format 2 and capabilities `000003ff`. Record the bitfile SHA-256 separately. The synthesis generics enable gate acknowledgement, pipelined Recycled v2 and sample replay. The ADC remains the default source until replay is explicitly armed.

The AMC502B bench test on 17 December 2026 used the image from `4ab6e19` with SHA-256 `655e4c6fa2096d9fca0ba85b0e22d4ca925e67868711d4b37fc28c0b5664d385`. Both links trained and all 36 signal-generator acquisitions completed with replay disabled. The routed design passed constrained setup by 2 ps and hold by 36 ps. On-board replay and beam operation remain unverified. A rebuild can report the same build ID with a different bitfile digest.

## What changed from v30.0.0

[Compare the releases](https://github.com/prebys/mu2e_UEM_firmware/compare/v30.0.0...v31.0.0). They share the application HDL for peak finding, FIFO recovery, trigger logic and replay. The 2025.2 build disables unused AMC transmit declarations, stages the receiver changes under `gtx-rx/`, upgrades the selected IP and adjusts the PCS clock references. The build creates a new project and keeps the historical XPR available for comparison.

The original 2025.2 image was briefly distributed under the v30.0.0 name. Identify older downloads by build ID and checksum. Build `6b24379d` belongs to v31.0.0. The Git tag identifies the reconstructed migration, while the release checksums identify the original compilation source.

## Run

Use Python 3.10+, Git, Bash, GHDL with VHDL-2008 and synthesis support, and Vivado 2025.2 with licensed Kintex-7 support, XSim and updatemem. Set `GHDL` and `VIVADO` to absolute executable paths if needed. Run from the checkout root, with a fresh output directory outside the checkout.

```sh
set -e
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s migration/vivado-2025.2 -v
python3 -B migration/vivado-2025.2/build.py --gtx --retarget-pcs-clock /var/tmp/uem-v29.14-2025.2
```

Use `--prepare-only` for staging alone. Run `python3 -B migration/vivado-2025.2/regression.py offline OUTPUT` for the standalone simulation sweep. A full build stops before Vivado on a failed or unavailable offline prerequisite. Require exit 0 and `AUTOMATED_PASS` in `regression/results.json` after the vendor FIFO models, monitor reapplication and routed checks. On failure preserve that directory, inspect the named logs and rerun in a fresh directory. Review CDC, timing coverage and warnings before testing the image. Automated checks cannot establish physical link training or live readout.

The native path applies [the training patch](gtx-rx/training.patch) to verified staging copies only. The [GTX manifest](gtx-rx/inputs.tsv) pins the six resulting files, including the shared ADC reset synchronizer and its fanout to both training controllers. The [Wizard recipe](gtx-rx/wizard.tcl) creates the RX transceivers and checks the decoded word alignment and clocks. Only five legacy IPs are upgraded. No old JESD products are added to the GTX project. For a separate comparison with the original JESD v3.1 checkpoint, replace `--gtx` with `--retain-jesd` (build `6b24379e`). Use `0b4b925` for the earlier v29.12 migration. Archived builds identify the buffered v29.12 candidate as `6b24341b`, the reset-only variant as `6b242f8b` and the reference as `6b22cb85`.

The v30.0.0 and v31.0.0 source projects share the LED exception `set_false_path -to [get_ports {nuled[*]}]`. Internal state-machine paths remain timed. For the original 2025.2 compilation the launcher applied this exception during staging. Moving it into the source XDC preserves the exact staged timing file. The upgraded Ethernet IP still requires the PCS clock retargeting option.

`--retarget-pcs-clock` translates four pin references in the staged XDC to the corresponding 125 MHz MMCM output in PCS/PMA 17.0. The PCS clock periods and clock groups are unchanged.

For GTX, compare `reports/before-post-route-opt.rpt` with `reports/timing.rpt`. The launcher adds 150 ps of intra-ADC setup uncertainty for one physical optimization pass, even when raw setup slack is positive. It checks that the 4 ns requirement and 35 ps effective uncertainty are restored before final reporting. The intermediate `margin-target.rpt` uses the tighter target. Other receiver modes retain the original conditional Explore pass.

The eight undriven AMC transmit outputs for lanes 4-7 are commented out in [the top-level port list](../../vivado_project/src/hdl/top_fmc228_pcie.vhd). Lane 0 Ethernet, receive declarations and the PLL reset are unchanged. The 2025.2 launcher no longer needs the post-route port removal script or its `--trim-unused-amc-tx` option. To use these lanes in a new design, check the AMC502 variant and backplane routing, implement the PCIe or XAUI transceivers, and verify pin and reference clock assignments. The legacy `pins_xaui.xdc` is outside the active constraint set.

The retained core has Git tree `397bef7d5389aefbbeaadca0658daf00e1f2c82e`. Its out-of-context DCP identifies Vivado 2016.2 build 1577090, the UEM part and top `jesd204_phy_1`. Its SHA-256 is `55feccba3f565d912c8daf51c7ff36f6a09425a689cda522e7268cda18b1b186`. The launcher inventories each retained file. Prior Vivado 2025.2 builds accepted this DCP for both JESD instances.

## Candidate regression

[regression.py](regression.py) runs the same checks separately with `offline [--quick] OUTPUT` or `reports EXISTING_BUILD OUTPUT`. Each takes a new output directory outside a checkout and writes `results.json`. The normal [build.py](build.py) invocation above puts it in the build's `regression/` directory. The receipt records the checkout, test and input hashes, launch options, tool versions and available bitfile SHA-256. Archived evidence is labeled separately.

| Exit | Meaning |
| --- | --- |
| 1 | A failed check blocks qualification. A candidate stops before synthesis if any prerequisite fails, is unavailable, or the test or recipe files change. |
| 77 | INCOMPLETE. A required tool, model or report is unavailable and no check failed. |
| 0 | Selected checks passed. Only a complete new candidate can receive AUTOMATED_PASS. Offline and archived subsets leave qualification NOT_EVALUATED. |

SKIP means outside the selected scope. Treat a missing receipt or IN_PROGRESS as incomplete. Review CDC, timing coverage, DRC warnings and IP changes separately. Monitor boot, link lock and actual acquisition require device evidence.

* [Offline simulations](regression_sims.py) cover acknowledged triggers, settings, RAW1/RAW4, packet recovery, UDP stress and byte-exact framing at eight clock offsets. The GTX tests exercise link training. Replay tests cover uploads, all 8,192 addresses, cross-slot joins and the live-input bypass. The quick subset uses two link phases and omits UDP stress and GHDL synthesis. The [detector](../../tests/sim_recycled/run.py) and [link](../../tests/sim_link/run.py) select `--pipelined-v2` for the v29.12 area algorithm. Its oracle merges clipped ten-quartet windows starting two quartets before each peak. Earlier scoreboards remain available for their matching revisions.
* [FIFO checks](regression_fifo.py) observe the actual height FIFO and both area banks on all four channels with ideal queues. At 4 ns write and 8 ns read periods, the selected synchronized asynchronous reset with FULL reset value 1 and safety disabled requires at least 8 ns asserted and 48 ns between pulses. The 24 ns phase recommendation is advisory. The checker conservatively excludes both enables until 240 ns after release, separately from width and spacing. See [AMD PG057, pp. 127–131](https://docs.amd.com/api/khub/documents/Ds0JjAYlvIFpRMxJMOrbRw/content#page=127). The [controls](../../tests/sim_link/fifo_controls_tb.vhd) include a 4 ns pulse that overlaps a read edge. `fifo-pins.tsv` and `recovery-pins.tsv` report times in ps and first enables relative to release.
* [Early peak benchmark](../../tests/sim_recycled/overlap.py) runs in both offline modes and every candidate. It checks the first eligible sample, all four lanes, a gate-end cut, both area banks and quiet rearm at eight read phases. It checks exact detector ticks (first height at 22, clipped area at 28) and returned words independently of physical write timing. The dense case has 33 distinct heights and four areas. Model FULL for 20, 24, 72, 80 and 272 ns after release with ordinary gates and 4 or 36 ns from clear to the first sample. Each physical write must wait until both FULL and the 240 ns guard clear. The suite also checks the first read, 39 reset-spacing combinations, and [capacity](../../tests/sim_recycled/capacity_tb.vhd) with synthetic producers. At 16,383 writes per bank, expect 16,383 heights and 10,922 complete six-word areas even with an oversized request. The 64-entry queues cover bounded recovery. A longer stall that exhausts a queue fails simulation.
* XSim runs the [FIFO scoreboard](../../tests/sim_compare/fifo/README.md) on generated behavioral and synthesized models, bound by XCI digest to the build audit. It exercises a 24 ns pulse and rapid rearm under the actual clock periods in addition to the long-reset control. This standalone test complements the pin observations on the application RTL. [Routed checks](regression_reports.py) verify the implementation evidence described below. They compare configuration bytes after reapplying the ELF to a separate image, or verify the saved comparison during archive review.

## Build inputs and effective settings

[inputs.tsv](inputs.tsv) supplies the role, VHDL library, path relative to `vivado_project/src`, and SHA-256 for each direct input. The fresh project reads the staged copies. The 61 base VHDL files use `hep337dev` (59), `common` (TextUtil) and `xil_defaultlib` (top). The GTX variant adds three VHDL files and omits the old JESD XCI, giving 76 direct inputs. The manifest includes both selected COE paths, the four XDCs from `constraints/imports` in project order, and the single implementation-scoped `monitor_amc502_fmc228.elf`. The three disabled VHDLs and five unscoped ELF alternatives belong to the legacy project. ELF scope is `microblaze_mcs_0`, cell `U0/microblaze_I`.

| UEM customization | Legacy core | Configuration required at the target |
| --- | --- | --- |
| gig_ethernet_pcs_pma_0 | gig_ethernet_pcs_pma 15.2 | AMC lane 0, 1000BASE-X, transceiver, 125 MHz refclk, shared logic in core, TXOUTCLK RX GMII source, autonegotiation and management disabled |
| jesd204_phy_1 | jesd204_phy 3.1 | Two instances, each four GTXE2 lanes, 10 Gb/s, 250 MHz refclk/core clock, 100 MHz DRP clock, PLL selections 3 |
| microblaze_mcs_0 | microblaze_mcs 3.0 | 100 MHz, little-endian monitor, 128 KiB, I/O bus, 115200 baud 8-bit UART with TX/RX |
| fifo_generator_0 | fifo_generator 13.1 | 64 × 1024 write, 32 × 2048 read |
| peakhigh_fifo | fifo_generator 13.1 | 64 × 16384 write, 32 × 32768 read |
| sumarea_fifo | fifo_generator 13.1 | 32 × 65536 write and read |

All three FIFOs use native independent-clock block RAM, standard FIFO mode, asynchronous reset and valid flags. The launcher explicitly keeps the reset safety circuit disabled, matching the 2016.2 XCI settings across the FIFO Generator upgrade. The peak reader buffers early records for at least 240 ns after FIFO reset release and honors FULL beyond that interval. Short gates can incur extra readout latency. The four top-level XDCs carry the board pins and clock/exception commands. IP-generated constraints are additional inputs to implementation.

The Tcl selects the 2025.2 `Flow_PerfOptimized_high` synthesis and default implementation strategies, retains the legacy synthesis options where the new run exposes them, and reports the actual run properties. The original XPR referenced `single_thread_param.tcl` before synthesis, optimization and bitstream writing. That file is absent. The new project omits those hooks. One job at a time limits run concurrency. The historical hooks' effects and strategy differences require review against the run logs.

## Evidence from an actual vendor run

- `reports/files.tsv` records actual file types, libraries and usage. The Tcl checks the part, top, selected constraints, ELF association and direct IP set. The source and constraint compile-order reports include vendor-generated files.
- `reports/original/` preserves the selected input XCIs. For each managed core the Tcl invokes the catalog upgrade when required, reacquires the IP object and records its current `IP_FILE`, `IPDEF`, lock state and `CONFIG.*`. The IP status, per-IP upgrade logs and license report capture catalog and checkout issues. The GTX path regenerates output products with the synthesis cache disabled. [AMD UG896 on upgrading IP by name](https://docs.amd.com/r/2025.2-English/ug896-vivado-ip/Upgrading-IP-using-a-Tcl-Command)
- [audit_ip.py](audit_ip.py) reads each new XCI named by Vivado. It checks its native 2025.2 identity and part, every old user-set component parameter and the frozen interface properties, FIFO synchronizers/reset behavior, JESD mode and monitor timer/interrupt settings against both the new serialization and live properties. `ip-comparison.json` lists added, removed and changed component parameters for review, including changes to defaults. It compares upgraded port names, directions and vector bounds to the actual UEM VHDL declarations. Extra outputs are recorded for review. Incompatible ports or required values stop the run. A retained JESD is checked by archived identity and DCP hash.
- After route, the design must have nine GTXE2 channels, complete routing, and zero error/critical-warning DRCs. The output includes I/O, clocks, clock interaction, CDC, exception coverage, timing with unconstrained paths, methodology, DRC and hierarchical utilization. Negative setup, hold or pulse-width metrics fail the launcher. Review endpoint coverage, remaining warnings and all IP deltas before qualification.
- The generated `monitor.mmi` must map `mcs_imp/U0/microblaze_I` to placed, little-endian 128 KiB memory. After successful bitstream writing the launcher inventories XCI, DCP, MMI and bitstream digests, and records the image SHA-256 and timing metrics. The MMI proves a placement/address association. Confirmation of BRAM contents against the selected ELF and monitor execution remains part of qualification.

## Earlier v28 migration evidence

[FINDINGS.md](FINDINGS.md) describes the earlier v28-derived build and its simulation comparisons. Reproduce those runs from commit `5b920f6`. This v29.14 design retains the upstream area and readout changes.

## Reference provenance

Matthew Jones's read-only ExtMonDAQ `AMC502_xaui_fmc228` build scripts and 2025.2 journals informed the explicit part/library selection, fresh IP products, scoped ELF and routed reports. The consulted backplane build uses a different top and two GT Wizard cores. A separate PCIe DMA design is also distinct from UEM. The reference PCS/PMA 17.0 customization selects RXOUTCLK and exposes an extra recovered-clock lock output. UEM requires TXOUTCLK. The reference MCS is v3.0, and the available JESD v4.0 XCIX identifies Vivado 2020.2. The checked-in recipe uses UEM files, settings and ELF exclusively.
