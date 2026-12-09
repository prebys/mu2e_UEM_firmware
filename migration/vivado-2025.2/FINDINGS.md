# UEM migration findings, 9 December 2026

**Offline parity observed. Vendor build and bench qualification open.** Both 2025.2 build modes prepared their inputs and returned 77 because this WSL2 host has no configured Vivado executable. There is no UEM 2025.2 generated project, upgraded XCI, vendor simulation, routed design or bitstream from this run. The staged six original XCIs identify 2016.2.

Implementation under test was clean commit `754df1e9900294e9ac2ecdd034b6d466c63ffbbd` on `t3/vivado-2025-2-migration`. The starting commit was `9daea7137366003c9f9bd4136867401667621ca6`, also the tip of `tests/uem-regression` at the time of verification. The frozen suite tree (`1c7fbb2b1ba32c92dfc5321233b9b996b6c9975b`), UEM source tree (`017cd5b379dd18cfe548d3e00c0fc1d6dcec3ea0`) and original XPR blob (`16a280cde0a2ad02ae170abcdec6290d94312c71`) match the starting commit. Changes to build inputs live under the separate migration directory.

## Frozen suite comparison

```sh
GHDL="$HOME/.cache/uem-regression/ghdl-5.0.1/usr/bin/ghdl" \
  "$HOME/.venvs/mu2e-ana28-cpu/bin/python" tests/baseline/run.py \
  --release 2025.2 --mutation --output /tmp/uem-2025.2-migration.rYWk2YB1/verified-frozen
```

Python 3.12.13, GHDL 5.0.1 mcode, Git 2.53.0 and make 4.4.1. Both releases returned **INCOMPLETE (77)**. Every check status and exit code matched the committed pre-migration run in `/tmp/uem-regression-baseline-committed/results.json`. The contracts and Vivado checks in this suite target the legacy XPR. The candidate was checked separately below.

| Frozen check | Both releases | Candidate observation |
| --- | --- | --- |
| Project contracts | PASS | Original XPR, four XDCs, six old XCI settings, clock/reset/RTL wiring and scoped ELF. |
| Trigger/CDC with mutation | PASS | 8,192 mask/FD/external combinations. The disabled external trigger failed the recognition counter assertion at 6150.1 ns. Of 16 completions, each fixed phase yielded either 16 readouts (four phases) or zero (four phases). The two varying-phase cases yielded eight each. |
| Framing and peak arithmetic | PARTIAL | Five checks passed, including 2,004 words across two triggers and all fields of 240 captured heights and 240 areas. The same three GHDL diagnostics reproduced at event_module.vhd:79, peakdata_stream.vhd:222 and peakfinding.vhd:437. |
| Decoder benchmark | PASS | 917.79 frames/s, 6.87 MiB/s. Same committed baseline run gave 914.02 frames/s, 6.84 MiB/s. The earlier published baseline measured 1,077.21 frames/s. This measures host decoding of the same 7,848-byte frame. Firmware throughput requires a capture. |
| Legacy decoder tests | KNOWN_FAILURE (5) | Zero tests ran. Import of the removed `name_to_event` failed during test discovery. |
| Archive | PASS | v28.x image SHA-256 `29bba9d9f68d04996d6f99e5e1507075d7c67434c9a6517ca149e89ad60cacc7`. |
| Monitor plan | PASS | Baseline compile/link recipe selected. Scoped ELF SHA-256 `879b780a1c46d499f2af559ff5ea526f7f13b5635033ea20a95cec955c541d06`. |
| Monitor rebuild | GAP (77) | Missing `mb-gcc` and generated BSP `microblaze_I/include/xparameters.h`. The new FPGA build supplies the existing ELF. |
| Vivado build | GAP (77) | Missing requested executable for each release. |
| Bench | GAP | Physical evidence remains open. |

The two decoder source trees are byte-identical. A same-session alternating benchmark with three runs per tree gave median rates of 955.15 frames/s for the baseline and 943.49 for the candidate. These small host workloads varied between runs.

## Candidate-specific evidence

The [launcher and build recipe](README.md) read a new manifest whose SHA-256 is `842099a1328bb610b753036d86e8898c0cda320c05cb452eff340c63118123f5`. The native workspace contains 53 VHDLs, two COEs, four XDCs, six XCIs and one scoped monitor ELF. It starts without old generated IP products. The explicitly retained variant inventories 29 original files in the JESD subtree, including its single archived DCP. All other cores start from their original XCI alone.

```sh
"$HOME/.venvs/mu2e-ana28-cpu/bin/python" migration/vivado-2025.2/test_candidate.py
```

Three candidate tests passed. They compared all 66 staged input files, ordering and libraries against the legacy run selections, checked the staged XCI/RTL contracts and tested the upgrade auditor using synthetic post-upgrade XCI/object pairs. Negative controls detected a stale MCS XCI, a four-to-two JESD lane edit, a four-to-two serial port width edit, TXOUTCLK-to-RXOUTCLK live property drift, a changed peak FIFO synchronizer depth and a changed retained JESD checkpoint. Tcl 9.0.4 parsed and compiled the build procedures and exercised the wrong-release guard. Vivado commands still need execution in the vendor interpreter.

The frozen trigger/mutation and framing scripts were also run directly against the native launcher's staged VHDLs by setting `UEM_ROOT` to the parent of its `vivado_project` output. The harness used a link to the same host decoder. The staged run reproduced the trigger scoreboard, phase losses, captured fields, 2,004 event words and the three expected framing diagnostics.

Local receipts are in `/tmp/uem-2025.2-migration.rYWk2YB1/`. See `verified-frozen/results.json`, its per-check logs, `verified-candidate-tests.log`, `verified-staged-{trigger,framing}.log`, `verified-{native,retained}.log`, and the two `verified-*/vivado_project/` input workspaces. The durable reproduction commands and measured outcomes are in this document.

## Vendor and physical qualification

- The local environment has no configured Vivado 2025.2 or 2016.2, xsim or MicroBlaze compiler. The default Linux/WSL install locations checked were empty. Builder part support, specific PCS/PMA, FIFO, MCS and JESD catalog revisions, and license status/checkouts remain unmeasured. The ExtMonDAQ journal concerns another top. AMD's removal of Kintex-7 support from JESD PHY v4.1 makes the fully native PHY upgrade the principal compatibility question. The retained option requires the 2025.2 linker to consume the UEM 2016.2 DCP with its constraints and licenses. [AMD PG198](https://docs.amd.com/r/en-US/pg198-jesd204-phy/Revision-History)
- On an authorized builder, use a fresh output directory for each mode. Inspect the generated XPR, effective properties and IP/port deltas, compile orders, actual implementation inputs, license status, and run logs. Confirm the nine GTX channels and their lane/quad locations, both JESD groups, reset/SYSREF behavior, the BRAM/ELF association and embedded bytes. The legacy pre-step hook is missing. Review run settings, log differences, unconstrained endpoints, exception coverage, CDC, timing, utilization and DRC. The older archived reports give WNS −0.063 ns and 3,459 DRC violations on a different revision. Current-source QoR deltas require fresh routed builds. [Frozen baseline findings](../../tests/baseline/BASELINE.md)
- The selected legacy XDCs include ten package-pin targets without matching declared ports. The source also leaves the FMC SYSREF vector undriven toward the receiver. Routed endpoint coverage and stable lane alignment after repeated resets need explicit evidence. The scope and stimulus for monitor startup, clock/JESD lock, 1000BASE-X, trigger phase/rearm, raw bytes, peak arithmetic and FIFO capacity/recovery are recorded in the frozen bench plan. Each board result needs an identified image, configuration and capture. [Contract findings](../../tests/baseline/contracts/README.md) · [Bench qualification](../../tests/baseline/BENCH.md)
