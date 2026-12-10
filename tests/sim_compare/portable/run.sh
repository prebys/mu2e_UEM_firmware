#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 3 ]]; then
    echo "Usage: $0 ghdl|xsim HDL_DIR NEW_OUTPUT_DIR" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
hdl=$(cd -- "$2" && pwd)
mkdir -- "$3"
cd -- "$3"
sha256sum "$hdl/TextUtil.vhd" "$hdl/sumarea_module.vhd" "$here/area_trace_tb.vhd" > inputs.sha256
case $1 in
    ghdl)
        ghdl=${GHDL:-ghdl}
        "$ghdl" --version > version.txt
        "$ghdl" -a --std=93 --work=common "$hdl/TextUtil.vhd" > compile.log 2>&1
        "$ghdl" -a --std=93 "$hdl/sumarea_module.vhd" "$here/area_trace_tb.vhd" >> compile.log 2>&1
        "$ghdl" --elab-run --std=93 area_trace_tb --assert-level=error > simulation.log 2>&1
        ;;
    xsim)
        xvhdl --version > version.txt 2>&1
        xvhdl --work common "$hdl/TextUtil.vhd" > compile.log 2>&1
        xvhdl --work work "$hdl/sumarea_module.vhd" "$here/area_trace_tb.vhd" >> compile.log 2>&1
        xelab work.area_trace_tb -s area_trace > elaborate.log 2>&1
        xsim area_trace -runall > simulation.log 2>&1
        ;;
    *) echo "Unknown simulator: $1" >&2; exit 2 ;;
esac
grep -Fq UEM_PORTABLE_AREA_COMPLETE simulation.log
if grep -Eq '^(Fatal|Error|Failure):' simulation.log; then
    echo "Simulator reported an error; see simulation.log" >&2
    exit 1
fi
python3 "$here/check_trace.py" trace.csv | tee result.txt
