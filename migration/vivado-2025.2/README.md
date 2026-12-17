# UEM v29.14 on Vivado 2025.2

This experimental build combines 16-block input 4 replay (`beacf09`), buffered FIFO recovery and its checks (`22da7de`), and the native GTX receiver with clean-word startup (`f489552`). The pipeline base is `e5362db`. The part is `xc7k420tffg1156-2`, the top is `top_fmc228_pcie` and the monitor remains version 1.05. The combined image reports build `6b24379d`, firmware `001d000e`, format 2 and capabilities `000003ff`. Record the bitfile SHA-256 separately. The synthesis generics enable gate acknowledgement, pipelined Recycled v2 and sample replay. The ADC remains the default source until replay is explicitly armed.

## Run

Use Python 3.10+, Git, Bash, GHDL with VHDL-2008 and synthesis support, and Vivado 2025.2 with licensed Kintex-7 support, XSim and updatemem. Set `GHDL` and `VIVADO` to absolute executable paths if needed. Run from the checkout root, with a fresh output directory outside the checkout.

```sh
set -e
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s migration/vivado-2025.2 -v
python3 -B migration/vivado-2025.2/build.py --gtx --retarget-pcs-clock /var/tmp/uem-v29.14-2025.2
```

Use `--prepare-only` for staging alone. Run `python3 -B migration/vivado-2025.2/regression.py offline OUTPUT` for the standalone simulation sweep. A full build stops before Vivado on a failed or unavailable offline prerequisite. Require exit 0 and `AUTOMATED_PASS` in `regression/results.json` after the vendor FIFO models, monitor reapplication and routed checks. On failure preserve that directory, inspect the named logs and rerun in a fresh directory. Review CDC, timing coverage and warnings before testing the image. Automated checks cannot establish physical link training or live readout.

The native path applies [the training patch](gtx-rx/training.patch) to verified staging copies only. The [GTX manifest](gtx-rx/inputs.tsv) pins the six resulting files, including the shared ADC reset synchronizer and its fanout to both training controllers. The [Wizard recipe](gtx-rx/wizard.tcl) creates the RX transceivers and checks the decoded word alignment and clocks. Only five legacy IPs are upgraded. No old JESD products are added to the GTX project. For a separate comparison with the original JESD v3.1 checkpoint, replace `--gtx` with `--retain-jesd` (build `6b24379e`). Use `0b4b925` for the earlier v29.12 migration.

Every 2025.2 run replaces the four AMC502 LED output delays and four register-specific exceptions in the staged `timing_fmc228_pcie.xdc` with `set_false_path -to [get_ports {nuled[*]}]`. These four pins drive visual indicators without a sampling clock. The internal state machine remains timed. The original 2016.2 XDC is unchanged.

`--retarget-pcs-clock` translates four pin references in the staged XDC to the corresponding 125 MHz MMCM output in PCS/PMA 17.0. The PCS clock periods and clock groups are unchanged. If routed setup slack is negative, one physical optimization pass runs under the same constraints.

The eight undriven AMC transmit outputs for lanes 4-7 are commented out in [the top-level port list](../../vivado_project/src/hdl/top_fmc228_pcie.vhd). Lane 0 Ethernet, receive declarations and the PLL reset are unchanged. The 2025.2 launcher no longer needs the post-route port removal script or its `--trim-unused-amc-tx` option. To use these lanes in a new design, check the AMC502 variant and backplane routing, implement the PCIe or XAUI transceivers, and verify pin and reference clock assignments. The legacy `pins_xaui.xdc` is outside the active constraint set.

The retained core has Git tree `397bef7d5389aefbbeaadca0658daf00e1f2c82e`. Its out-of-context DCP identifies Vivado 2016.2 build 1577090, the UEM part and top `jesd204_phy_1`. Its SHA-256 is `55feccba3f565d912c8daf51c7ff36f6a09425a689cda522e7268cda18b1b186`. The launcher inventories each retained file. Prior Vivado 2025.2 builds accepted this DCP for both JESD instances.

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
