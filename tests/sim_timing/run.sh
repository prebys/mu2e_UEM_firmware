#!/usr/bin/env bash
# Usage: bash tests/sim_timing/run.sh [new-output-directory]
# Set UEM_LONG_GATE=1 to add a full 300M-tick acquisition in NVC.
# GHDL and NVC may specify absolute paths to the corresponding tools.
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd)
hdl="$here/../../vivado_project/src/hdl"
if (( $# )); then
    mkdir -- "$1"
    out=$(cd -- "$1" && pwd)
else
    out=$(mktemp -d "${TMPDIR:-/tmp}/uem-timing.XXXXXXXX")
fi
echo "Timing simulation output in $out"
cd "$out"

ghdl=${GHDL:-ghdl}
"$ghdl" --version
args=(--std=08 -frelaxed-rules)
"$ghdl" -a "${args[@]}" --work=common "$hdl/TextUtil.vhd"
"$ghdl" -a "${args[@]}" "$hdl"/{adc_trigger,sumarea_module}.vhd "$here"/{gate_timer_tb,fifo_clear_tb,long_gate_tb}.vhd
"$ghdl" -r "${args[@]}" gate_timer_tb --assert-level=error
"$ghdl" -r "${args[@]}" fifo_clear_tb --assert-level=error
"$ghdl" -r "${args[@]}" long_gate_tb -gticks=25000 --assert-level=error
python3 -B "$here/format_check.py" "$out/gmii"

if [[ ${UEM_LONG_GATE:-0} = 1 ]]; then
    nvc=${NVC:-nvc}
    mkdir "$out/nvc"
    cd "$out/nvc"
    "$nvc" --version
    args=(--std=2008 -L .)
    "$nvc" "${args[@]}" --work=common -a "$hdl/TextUtil.vhd"
    "$nvc" "${args[@]}" -a "$hdl"/{adc_trigger,sumarea_module}.vhd "$here"/{gate_timer_tb,fifo_clear_tb,long_gate_tb}.vhd
    for tb in gate_timer_tb fifo_clear_tb long_gate_tb; do
        "$nvc" "${args[@]}" -e "$tb" -r --exit-severity=error "$tb"
    done
fi
