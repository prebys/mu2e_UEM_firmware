# Pre-migration baseline, 9 December 2026

The firmware under test is `eddc63987ef9a639c270f6837a61d989cdd60aac`. Its XPR blob is `16a280cde0a2ad02ae170abcdec6290d94312c71` and its `vivado_project/src` tree is `017cd5b379dd18cfe548d3e00c0fc1d6dcec3ea0`. Both match `0fe02fd`, the v28.x commit whose author reported working hardware. The runtime trace covers the trigger, event builder, peak arithmetic and host decoder at subsystem depth.

The measured command was the WSL invocation in [the runner guide](README.md), with `--output /tmp/uem-regression-baseline-measured`. The result was **INCOMPLETE**, exit 77. The host ran Ubuntu 26.04 under WSL2, Python 3.12.13, GHDL 5.0.1 mcode (GNAT 14.2.0), make 4.4.1 and Git 2.53.0. The GHDL Ubuntu packages were verified against the package-index SHA-256 digests and extracted to a user cache. Vivado 2016.2, Vivado 2025.2, xsim and mb-gcc were unavailable on this build host. A local reference copy includes Tcl and journals for Matthew's 2025.2 build. Remote runtime and license availability remain unverified.

| Check | Observed result | Wall seconds |
| --- | --- | ---: |
| Project contracts | Pass. Part, top, four active XDCs, six XCI customizations, clock/reset wiring, UART and 128 KiB MicroBlaze memory contract. A temporary four-to-two JESD lane edit failed. | 0.058 |
| Trigger and CDC | Pass against saved behavior. 8,192 mask/FD/external cases, rearm, busy, delayed capture and phase sweeps. The external-recognition mutation failed the expected counter assertion at 6150.1 ns. Its scratch copy was discarded. | 5.478 |
| Framing and peaks | Partial. Five checks passed, including 2,004 event words and every decoded field for 240 heights and 240 areas. Three known GHDL failures reproduced. | 0.420 |
| Decoder throughput | 1,077 reference frames/s, 8.06 MiB/s median for the 7,848-byte frame. CPU benchmark after warmup, five batches of 20 frames. | 0.170 |
| Existing repository unittest | Known failure in setup, zero tests executed. The suite imports the removed name_to_event from python_analysis.hex_check. | 0.330 |
| Historical evidence | Pass for archival identity and report extraction. | 0.109 |
| Monitor make recipe | Pass for compile and link plan. Scoped and Debug ELFs both hash to `879b780a1c46d499f2af559ff5ea526f7f13b5635033ea20a95cec955c541d06`. | 0.047 |
| Monitor rebuild | Gap. Missing mb-gcc and generated BSP microblaze_I/include/xparameters.h. The checked-in BSP libraries and ELF are available. | 0.122 |
| Clean FPGA build | Gap. No 2016.2 executable. XPR references an absent single_thread_param.tcl at synth_design, opt_design and write_bitstream. Current timing, utilization, route, DRC, CDC, license checkout and bitstream remain unverified. | 0.113 |
| Bench | Gap. Full digitizer-to-UDP operation and physical qualification are outstanding. | — |

## Findings that affect migration acceptance

The trigger produces a single 4 ns completion pulse. With an 8 ns readout clock, 16 source completions yielded 16 readouts at each of four fixed phases and zero at each of the other four. Two varying-phase tests each delivered eight. These ideal-clock simulations characterize the digital handoff. The in-crate phase relationship, metastability and beam losses need independent measurements. Delayed self-trigger feedback also showed phase sensitivity. With a delay of 1,022 ticks, capture was still asserted after the 2,048-clock observation window.

Strict GHDL rejects the signal-derived elaboration constant at event_module.vhd:79. Relaxed elaboration defaults to one subevent. The two longer readout tests hit counter underflows at peakdata_stream.vhd:222 and peakfinding.vhd:437. The checks preserve those diagnostics and require the full scoreboards if they disappear. The capture's multi-subevent decoder check and the single-subevent event-builder simulation exercise different boundaries. [Framing details](framing/README.md)

The design drives a single 1000BASE-X PCS/PMA lane. Its two JESD RX groups each use four lanes. SYSREF consumption and XDC endpoint coverage warrant routed and bench checks. [Contract details](contracts/README.md)

The subsequent [Vivado 2016.2 build on mu2euem](VIVADO-2016.2.md) records the missing-hook failure, the successful scratch-project retry and measured routed results.

## Archival evidence

The image at `0fe02fd:vivado_project/project_dir/mu2e_UEM_firmware.runs/impl_1/top_fmc228_pcie.bit` is 8,039,723 bytes. Its header identifies 2016.2, 7k420tffg1156 and 27 February 2026 at 16:46:34. SHA-256 is `29bba9d9f68d04996d6f99e5e1507075d7c67434c9a6517ca149e89ad60cacc7`. The March capture identifies v28.4 in a host-maintained header. The exact image digest used for that capture is unverified.

An **earlier design** has routed reports in `e810068:mu2e_UEM_firmware.runs/impl_1` dated 13 September 2023, Vivado 2016.2 build 1577090. WNS was −0.063 ns, TNS −0.556 ns over 24 failing endpoints, WHS +0.063 ns and WPWS +0.125 ns. The reports list 24,158 LUTs, 19,624 registers, 201 block RAM tiles, 31 DSPs and 3,459 DRC violations. The v28.x archive lacks corresponding routed reports. Current-source timing and utilization deltas require a fresh build.
