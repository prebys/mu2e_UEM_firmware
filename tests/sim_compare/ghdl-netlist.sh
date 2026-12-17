#!/usr/bin/env bash
# Re-run the portable readout arithmetic and trigger scoreboards on GHDL's
# synthesized functional VHDL. The DUTs have no vendor primitive dependencies.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "Usage: $0 STAGED_HDL_DIR NEW_OUTPUT_DIR" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
hdl=$(cd -- "$1" && pwd)
mkdir -- "$2"
cd -- "$2"
out=$PWD
ghdl=${GHDL:-ghdl}
"$ghdl" --version > version.txt
sha256sum "$hdl"/{TextUtil,sumarea_module,adc_trigger}.vhd > inputs.sha256
mkdir synth
cd synth
"$ghdl" -a --std=93 --work=common "$hdl/TextUtil.vhd"
"$ghdl" -a --std=93 "$hdl/sumarea_module.vhd" "$hdl/adc_trigger.vhd"
for dut in sumarea_module adc_trigger; do
    "$ghdl" --synth --std=93 "$dut" > "$dut.netlist.vhd" 2> "$dut-synth.log"
done
cd "$out"
mkdir netlist
cp "$hdl/TextUtil.vhd" netlist/
cp synth/sumarea_module.netlist.vhd netlist/sumarea_module.vhd
GHDL="$ghdl" "$here/portable/run.sh" ghdl "$out/netlist" "$out/area"
mkdir trigger
cd trigger
"$ghdl" -a --std=08 ../synth/adc_trigger.netlist.vhd "$here/../baseline/trigger/adc_trigger_tb.vhd"
"$ghdl" --elab-run --std=08 adc_trigger_baseline_tb --assert-level=error > simulation.log 2>&1
grep -F 'PASS 8192' simulation.log
