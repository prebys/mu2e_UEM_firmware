# Vivado 2016.2 reference build on mu2euem

On 9 December 2026 the build used frozen commit `9daea7137366003c9f9bd4136867401667621ca6`, Vivado 2016.2 build 1577090, top `top_fmc228_pcie` and part `xc7k420tffg1156-2`. The host verified the input archive SHA-256 `a527d4da946e87b990922736c55ce6887de84b809086bc61930fda1f71258bb3`. No previous top-level run directory was in that archive.

The exact-project attempt regenerated the IP products and completed all 14 out-of-context synthesis jobs. It stopped before top-level synthesis when the generated script tried to source `single_thread_param.tcl`. The saved XPR references that missing hook before synthesis, optimization and bitstream generation. Its original contents are unknown.

The retry reused the 14 fresh IP checkpoints, cleared the three hook properties in the scratch project, and reset top-level synthesis. The RTL, XCI, XDC, ELF and synthesis/implementation strategies came from the frozen commit. Vivado reported `Memdata 28-144` for `monitor_amc502_fmc228.elf`, confirming the BRAM initialization used the scoped MicroBlaze ELF (SHA-256 `879b780a1c46d499f2af559ff5ea526f7f13b5635033ea20a95cec955c541d06`). This run used the archived executable.

The retry exited 0 with a fresh 7,853,927-byte bitstream, SHA-256 `9d8eaf6dff27bcddeb318bc76809c0e277f400f2b430db496fb7965ac64b8d26`. The first attempt took 21 min 58 s, the retry 22 min 50 s including the routed reports. Host and local SHA-256 values matched for the bitstream and all seven reports. Hardware qualification is open.

| Routed measurement | Result |
| --- | --- |
| Route | All 34,973 routable nets fully routed, zero routing errors |
| Setup / hold / pulse width | WNS +0.057 ns, WHS +0.043 ns, WPWS +0.125 ns, zero failing analyzed endpoints |
| Utilization | 21,441 LUTs, 17,724 registers, 453 block RAM tiles, 31 DSPs |
| Default routed DRC | 12,955 findings, all Warning or Advisory |
| Clock-domain crossing (CDC) report | 4,408 paths marked Critical, including crossings from trigger-mask configuration into the active trigger logic. This separate report remains relevant even with positive slack. |

## Interpreting the warnings

For upgrade review, compare completed phases and exact objects. Keep an existing warning visible if it affects a UEM acceptance test. A change to an established board-support or vendor-IP warning warrants attention when the object, impact, or build outcome changes. Keep the review scoped to UEM behavior and build acceptance.

| Disposition for this run | Evidence | Use in the upgrade comparison |
| --- | --- | --- |
| UEM readout behavior | Two `Synth 8-3512` messages point to a decrement outside the declared range in the height and area readers at lines 437 and 487 of [peakfinding.vhd](../../vivado_project/src/hdl/peakfinding.vhd). The height case also fails a GHDL range check. The readout transitions use separate counters. | Vivado 2016.2 synthesized it. The initial 2025.2 top-level synthesis stopped at line 437. This is a confirmed migration blocker. Keep the nonempty-peak regression and compare the resulting host payload after the candidate fix. |
| UEM reset and first-event behavior | 12,684 of 12,955 routed DRC findings are `REQP-1839`. Every one concerns a block RAM control fed by a register with asynchronous set/reset in the four channels' peak-height or area FIFO IPs. | Treat this as one reset/first-event bench question. After reset, use a fixed ADC pattern and confirm that the first event has the expected heights and areas. Repeated messages do not establish data corruption. |
| Timing coverage | Twelve `Timing 38-316` messages compare 10 ns out-of-context FIFO read clocks with 8 ns in the design. The routed timing report also lists two I²C register/latch pins without clocks, one internal pin without a maximum-delay constraint, 18 input ports without input delays, and 29 outputs without output delays. | Compare the actual routed clocks and coverage alongside slack. Retain the existing exclusions as evidence when interpreting 2025.2 timing. |
| Constraint noise with a known source | Many `Constraints 18-401` messages come from one I²C false-path wildcard matching combinational objects on [timing_fmc228_pcie.xdc line 59](../../vivado_project/src/constraints/imports/timing_fmc228_pcie.xdc#L59). Ten `Common 17-55` critical warnings appear when [pins_amc502.xdc](../../vivado_project/src/constraints/imports/pins_amc502.xdc) selects absent AMC lane 2/3 and clock pins. The active Ethernet link uses lane 0. | Keep the exact affected endpoints as baseline. Escalate an unmatched active pin or a change in timing-exception coverage. |
| Expected synthesis messages | Four `Synth 8-312` messages drop simulation-only VHDL report statements. Sixteen `Synth 8-5640` messages concern four named unused legacy peak output ports repeated across four channels. | Low priority for these specific statements and ports. A new signal with the same ID gets its own entry. |

The top-level synthesis run log contains 217 warning lines. The implementation run log contains 1,255 warning and 10 critical-warning lines. These counts exclude the IP runs and duplicate wrapper output. The [warning comparison tool](vivado_warnings.py) indexes ordinary warnings, critical warnings and errors in the selected logs. Use the routed DRC and CDC reports directly for their full finding lists. Vivado caps some console message IDs.

## Recheck the archived IP netlists

From the repository root, run `python3 tests/baseline/compare_ip.py /path/to/ip-comparison` with the reference build's `active-dcps.txt` and `rebuilt/` in that directory. The [comparison script](compare_ip.py) reads the original checkpoints from commit `0fe02fd` in the current repository. Compare its JSON output with the saved `netlists.json`. The `equal_edif` field compares netlists after removing tool metadata. The file hashes cover the entire checkpoints.
