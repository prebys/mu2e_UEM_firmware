# UEM firmware regression suite

These HDL benches target the pre-migration design. Point `--source` at a clean reference checkout such as `f7e105d`. For the current RTL, use the [candidate regression](../../migration/vivado-2025.2/README.md#candidate-regression).

```sh
python3 tests/baseline/run.py --source /absolute/path/to/reference --mutation
```

The runner prints the new results directory, per-check status and wall times. It writes `results.json` and individual logs. Use `--output` to name a new directory. Checks exercise the target's working files. For a release comparison, use clean commits and retain both result directories. FPGA and SDK builds run in disposable project copies inside the results.

Use Python 3.10+, Git, Bash, make and GHDL with VHDL-2008 support. Set `GHDL` to an absolute executable when needed. pandas is used only by the legacy repository unittest. On the baseline WSL host this command selects the available tools.

```sh
GHDL="$HOME/.cache/uem-regression/ghdl-5.0.1/usr/bin/ghdl" \
  "$HOME/.venvs/mu2e-ana28-cpu/bin/python" tests/baseline/run.py --source /absolute/path/to/reference --mutation
```

To check just the current decoder against the saved March capture, run `PYTHONPATH=. python3 tests/baseline/framing/check.py capture` from the repository root. Expect 240 heights and 240 areas, followed by the multi-subevent and recovery check.

## Reading results

| Check | Evidence |
| --- | --- |
| contracts | Active XPR, XCI settings, XDC commands, top-level connections and scoped ELF. [Contract coverage](contracts/README.md) |
| trigger | Mask truth table, recognition, rearm, busy, gate lengths, sampled external input, feedback and transfer to the readout clock. With `--mutation`, a temporary behavioral change must fail for the specified reason. |
| framing | Peak and area writes, channel mux, acquisition framing and captured data. Known simulator failures have diagnostic checks and full scoreboards if repaired. [Fixture and oracle](framing/README.md) |
| decode-benchmark | CPU decoding of a captured subevent. Five timed 20-frame batches after a warmup. Compare medians on the same host and Python environment. |
| existing-decoder-tests | Runs the repository unittest module and records the actual exit code. |
| archive | Verifies the v28.x image digest and extracts older timing, utilization and DRC. Shallow clones may lack these two commits. [Baseline findings](BASELINE.md) |
| monitor-plan / monitor-build | Exercises the selected SDK make recipe. With mb-gcc and matching generated BSP headers, recompiles the monitor from source against the checked-in BSP. Records the rebuilt ELF digest and compares it with the XPR input. |
| vivado-build | Select the vendor environment or set `VIVADO`. Default release is 2016.2. `--release 2025.2` requires that exact release. This check exercises the XPR flow. A replacement Tcl flow needs its own actual build and effective project reports. |
| bench | [Physical qualification record](BENCH.md). The offline suite leaves this check open. |

Exit 1 indicates an unexpected failure. Exit 77 means the suite has a gap, partial check, or known failure. Compare individual check statuses. A passing trigger comparison includes the baseline's phase-dependent losses.

For a vendor build, preserve the output directory after success or failure. Review the IP status, timing, utilization, clock interactions, CDC, DRC, route status, implementation log and bitstream digest together. The Tcl checks run status, regenerates managed IP products and requests post-route reports. The [2016.2 build and warning review](VIVADO-2016.2.md) records the exact-project failure and the successful retry on mu2euem.

## Compare build warnings

Select one authoritative log per phase. Use the same phase labels for both builds. For example, use the top synthesis and implementation run logs, then add each out-of-context IP run under its own label when comparing IP builds. Avoid combining a wrapper log with the child log it reproduces.

```sh
python3 tests/baseline/vivado_warnings.py inventory --root "$project2016" \
  synth="$synth2016/runme.log" impl="$impl2016/runme.log" > warnings-2016.json
python3 tests/baseline/vivado_warnings.py inventory --root "$project2025" \
  synth="$synth2025/runme.log" impl="$impl2025/runme.log" > warnings-2025.json
python3 tests/baseline/vivado_warnings.py diff warnings-2016.json warnings-2025.json
```

Set each `--root` to the build prefix **as printed in that log**, choosing corresponding roots so the remaining source paths agree (e.g., `src/hdl/…`). The inventory keeps the phase, ID and text of each diagnostic's first line, including reported objects and source locations. It records counts by severity and a log line number for inspecting continuation text. The diff lists new, removed and changed entries. Compare completed phases and retain the original logs for context. Message limits in Vivado can cap the reported counts. A recurring warning still requires an engineering disposition.
