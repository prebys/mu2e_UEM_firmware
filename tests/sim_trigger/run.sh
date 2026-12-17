#!/usr/bin/env bash
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd)
hdl="$here/../../vivado_project/src/hdl"
ghdl=${GHDL:-ghdl}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"

bash "$here/../run_trigger_readout.sh"
"$ghdl" -a --std=08 "$hdl/adc_trigger.vhd" "$here/trigger_decision_tb.vhd"
for half_period in 1999919 2000000 2000081; do
  "$ghdl" -r --std=08 trigger_decision_tb "-ghalf_period_fs=$half_period" --assert-level=error
done

# SPI, JESD IP and peak finders are unbound here. The clock and peak response
# models below leave the trigger, bus and formatter logic unchanged.
"$ghdl" -a --std=08 --work=unisim "$here/clock_model.vhd"
"$ghdl" -a --std=08 --work=hep337dev -frelaxed-rules \
  "$hdl/iobus.vhd" "$hdl/fmc228.vhd" "$hdl/adc_trigger.vhd" "$hdl/event_module.vhd" \
  "$hdl/uem_readout_control.vhd" "$hdl/uem_raw_readout.vhd" "$hdl/peakdata_stream.vhd" \
  "$hdl/uem_stream_adc.vhd" "$hdl/uem_acquisition_settings.vhd" "$hdl/replay_presets.vhd" "$hdl/uem_replay_ram.vhd" \
  "$here/empty_peaks.vhd" "$hdl/fmc228_interface.vhd"
"$ghdl" -a --std=08 -frelaxed-rules "$here/fmc_trigger_tb.vhd"
for variant in -guse_ack=false -gbuild_id=0 -gbuild_id=1234 -gbuild_id=2147483647; do
  "$ghdl" -r --std=08 -frelaxed-rules fmc_trigger_tb "$variant" --assert-level=error
done
# Check both the pipelined v29.12 identity and the v29.14 replay identity.
"$ghdl" -r --std=08 -frelaxed-rules fmc_trigger_tb -guse_recycled_v2=true -gminor=12 \
  -gbuild_id=1797442437 --assert-level=error
"$ghdl" -r --std=08 -frelaxed-rules fmc_trigger_tb -guse_recycled_v2=true -gminor=14 \
  -guse_sample_replay=true -gfeatures=1023 -gbuild_id=1797535645 --assert-level=error
