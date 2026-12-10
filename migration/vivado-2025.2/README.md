# UEM build candidate for Vivado 2025.2

The candidate builds a new project for `xc7k420tffg1156-2` with `top_fmc228_pcie` as its top. It takes its firmware inputs from UEM baseline `9daea7137366003c9f9bd4136867401667621ca6`. The local offline results and outstanding qualification are recorded in [FINDINGS.md](FINDINGS.md).

## Run

Use Python 3.10+ and Git. On an authorized build host, initialize its licensed Vivado **2025.2** environment with Kintex-7 support. The launcher uses `vivado` on PATH or the executable named by `VIVADO`. From the repository root, choose a fresh output path outside any Git checkout for each invocation.

```sh
python3 migration/vivado-2025.2/build.py /tmp/uem-native-2025.2
```

This is the all-native attempt. It starts with six UEM XCI customizations and zero generated IP products. To inspect and hash the selected inputs without running Vivado, add `--prepare-only`. Without that option, exit 77 records an absent or mismatched tool release after staging. A vendor, contract, or timing failure returns a nonzero error and leaves the work directory available for diagnosis.

AMD removed 7-series support from JESD204 PHY v4.1. A second, explicitly mixed build can retain UEM's own v3.1 PHY and upgrade the other five cores. It requires the baseline commit in local Git history. Vivado must recognize the archived XCI with its products, use its DCP, link both PHY instances and complete its ordinary IP, licensing and bitstream checks. [AMD PG198 revision history](https://docs.amd.com/r/en-US/pg198-jesd204-phy/Revision-History) · [AMD UG896 on locked IP with output products](https://docs.amd.com/r/2025.2-English/ug896-vivado-ip/Understanding-IP-States-Within-a-Project)

```sh
python3 migration/vivado-2025.2/build.py --retain-jesd /tmp/uem-retained-jesd-2025.2
```

On ExtMon, 2025.2 synthesis of the unmodified RTL stopped at
`peakfinding.vhd:437` because the unused `count` signal has range 0 to 0 and
decrements below zero. To reproduce the build that passed synthesis, use:

```sh
python3 migration/vivado-2025.2/build.py --retain-jesd --omit-unused-counters /tmp/uem-retained-readout-2025.2
```

The optional patch removes unused counter declarations and assignments in the
staged copies of `peakfinding` and `peakdata_stream`. The launcher verifies the
frozen inputs first, records the patch digest in `build-input.txt` and writes
the effective input digests to the output's `inputs.tsv`. Both frozen
full-payload readout scoreboards pass with this patch.

The ExtMon implementation uses two additional migration options:

```sh
python3 migration/vivado-2025.2/build.py --retain-jesd --omit-unused-counters \
    --retarget-pcs-clock --trim-unused-amc-tx /tmp/uem-extmon-2025.2
```

`--retarget-pcs-clock` corrects four pin references in the staged timing XDC.
The 17.0 PCS/PMA moved the MMCM under `txoutclk_wiz_i/inst`. The 8 ns output
still feeds the same user clock. The two asynchronous clock relationships
match the 2016.2 constraints. `--trim-unused-amc-tx` restores 2016.2's
post-opt removal of the eight undriven differential TX outputs on AMC lanes
4 through 7. The hook requires a single permanently disabled OBUFT per port,
with its data input tied low and its tristate input tied high. It aborts on
any other connectivity. The launcher trims these outputs on the routed design
and runs one post-route physical optimization pass if setup slack is negative.
The pass changes placement or routing with the same timing constraints.

The retained core has Git tree `397bef7d5389aefbbeaadca0658daf00e1f2c82e`. Its out-of-context DCP identifies Vivado 2016.2 build 1577090, the UEM part and top `jesd204_phy_1`. Its SHA-256 is `55feccba3f565d912c8daf51c7ff36f6a09425a689cda522e7268cda18b1b186`. The launcher inventories each retained file. Acceptance of that DCP in 2025.2 remains a vendor build question.

## Build inputs and effective settings

[inputs.tsv](inputs.tsv) supplies the role, VHDL library, path relative to `vivado_project/src`, and SHA-256 for each direct input. The fresh project reads the staged copies. The 53 enabled VHDL files use `hep337dev` (51), `common` (TextUtil) and `xil_defaultlib` (top). The manifest includes both selected COE paths, the four XDCs from `constraints/imports` in project order, and the single implementation-scoped `monitor_amc502_fmc228.elf`. The three disabled VHDLs and five unscoped ELF alternatives belong to the legacy project. ELF scope is `microblaze_mcs_0`, cell `U0/microblaze_I`.

| UEM customization | Legacy core | Configuration required at the target |
| --- | --- | --- |
| gig_ethernet_pcs_pma_0 | gig_ethernet_pcs_pma 15.2 | AMC lane 0, 1000BASE-X, transceiver, 125 MHz refclk, shared logic in core, TXOUTCLK RX GMII source, autonegotiation and management disabled |
| jesd204_phy_1 | jesd204_phy 3.1 | Two instances, each four GTXE2 lanes, 10 Gb/s, 250 MHz refclk/core clock, 100 MHz DRP clock, PLL selections 3 |
| microblaze_mcs_0 | microblaze_mcs 3.0 | 100 MHz, little-endian monitor, 128 KiB, I/O bus, 115200 baud 8-bit UART with TX/RX |
| fifo_generator_0 | fifo_generator 13.1 | 64 × 1024 write, 32 × 2048 read |
| peakhigh_fifo | fifo_generator 13.1 | 64 × 16384 write, 32 × 32768 read |
| sumarea_fifo | fifo_generator 13.1 | 32 × 65536 write and read |

All three FIFOs use native independent-clock block RAM, standard FIFO mode, asynchronous reset and valid flags. The unchanged VHDL selects clock sources, reset sequencing, trigger/CDC behavior, event framing and stream order. The four top-level XDCs carry the board pins and clock/exception commands. IP-generated constraints are additional inputs to implementation.

The Tcl selects the 2025.2 `Flow_PerfOptimized_high` synthesis and default implementation strategies, retains the legacy synthesis options where the new run exposes them, and reports the actual run properties. The original XPR referenced `single_thread_param.tcl` before synthesis, optimization and bitstream writing. That file is absent. The new project omits those hooks. One job at a time limits run concurrency. The historical hooks' effects and strategy differences require review against the run logs.

## Evidence from an actual vendor run

- `reports/files.tsv` records actual file types, libraries and usage. The Tcl checks the part, top, selected constraints, ELF association and direct IP set. The source and constraint compile-order reports include vendor-generated files.
- `reports/original/` preserves the six input XCIs. For each managed core the Tcl invokes the catalog upgrade when required, reacquires the IP object and records its current `IP_FILE`, `IPDEF`, lock state and `CONFIG.*`. The IP status, per-IP upgrade logs and license report capture catalog and checkout issues. The native path regenerates output products with the synthesis cache disabled. [AMD UG896 on upgrading IP by name](https://docs.amd.com/r/2025.2-English/ug896-vivado-ip/Upgrading-IP-using-a-Tcl-Command)
- [audit_ip.py](audit_ip.py) reads each new XCI named by Vivado. It checks its native 2025.2 identity and part, every old user-set component parameter and the frozen interface properties, FIFO synchronizers/reset behavior, JESD mode and monitor timer/interrupt settings against both the new serialization and live properties. `ip-comparison.json` lists added, removed and changed component parameters for review, including changes to defaults. It compares upgraded port names, directions and vector bounds to the actual UEM VHDL declarations. Extra outputs are recorded for review. Incompatible ports or required values stop the run. A retained JESD is checked by archived identity and DCP hash.
- After route, the design must have nine GTXE2 channels, complete routing, and zero error/critical-warning DRCs. The output includes I/O, clocks, clock interaction, CDC, exception coverage, timing with unconstrained paths, methodology, DRC and hierarchical utilization. Negative setup, hold or pulse-width metrics fail the launcher. Review endpoint coverage, remaining warnings and all IP deltas before qualification.
- The generated `monitor.mmi` must map `mcs_imp/U0/microblaze_I` to placed, little-endian 128 KiB memory. After successful bitstream writing the launcher inventories XCI, DCP, MMI and bitstream digests, and records the image SHA-256 and timing metrics. The MMI proves a placement/address association. Confirmation of BRAM contents against the selected ELF and monitor execution remains part of qualification.

## Reference provenance

Matthew Jones's read-only ExtMonDAQ `AMC502_xaui_fmc228` build scripts and 2025.2 journals informed the explicit part/library selection, fresh IP products, scoped ELF and routed reports. The consulted backplane build uses a different top and two GT Wizard cores. A separate PCIe DMA design is also distinct from UEM. The reference PCS/PMA 17.0 customization selects RXOUTCLK and exposes an extra recovered-clock lock output. UEM requires TXOUTCLK. The reference MCS is v3.0, and the available JESD v4.0 XCIX identifies Vivado 2020.2. The checked-in recipe uses UEM files, settings and ELF exclusively.
