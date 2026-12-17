#!/usr/bin/env bash
set -eu

root=$(cd -- "$(dirname -- "$0")/.." && pwd)
ghdl=${GHDL:-ghdl}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"

hdl="$root/vivado_project/src/hdl"
"$ghdl" -a --std=08 -frelaxed-rules \
  "$hdl/adc_trigger.vhd" "$hdl/event_module.vhd" "$hdl/uem_readout_control.vhd" \
  "$root/tests/trigger_readout_tb.vhd"

run() {
  "$ghdl" -r --std=08 -frelaxed-rules trigger_readout_tb "$@" --assert-level=error
}

run -gphase_ps=500
run -gphase_ps=2500 -gexpected_readouts=0
for phase in 500 1500 2500 3500 4500 5500 6500 7500; do
  run "-gphase_ps=$phase" -guse_ack=true
done
