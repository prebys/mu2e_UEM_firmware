#!/usr/bin/env bash
set -eu

root=$(cd -- "$(dirname -- "$0")/../.." && pwd)
ghdl=${GHDL:-ghdl}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"

hdl="$root/vivado_project/src/hdl"
"$ghdl" -a --std=08 -frelaxed-rules "$hdl/adc_trigger.vhd" "$hdl/uem_readout_control.vhd" \
  "$hdl/uem_raw_readout.vhd" "$hdl/event_module.vhd" "$root/tests/sim_raw_readout/raw_readout_tb.vhd"

for phase in 500 1500 2500 3500 4500 5500 6500 7500; do
  for timed in false true; do
    "$ghdl" -r --std=08 -frelaxed-rules raw_readout_tb "-gphase_ps=$phase" "-gtimed=$timed" --assert-level=error
  done
done
