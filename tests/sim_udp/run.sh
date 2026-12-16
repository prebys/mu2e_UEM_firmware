#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
hdl="$here/../../vivado_project/src/hdl"
ghdl=$(command -v "${GHDL:-ghdl}")
work=$(mktemp -d "${TMPDIR:-/tmp}/uem-udp.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"

"$ghdl" --version
args=(--std=08 -frelaxed-rules)
"$ghdl" -a "${args[@]}" "$hdl"/{lfsr_n,gbe_stream_buffer}.vhd "$here/buffer_tb.vhd"
"$ghdl" -r "${args[@]}" buffer_tb --assert-level=error --ieee-asserts=disable-at-0

# Inject records into the production readers for the saturation tests.
"$ghdl" -a "${args[@]}" "$here"/{fifo_models,peak_stimulus}.vhd "$hdl"/{recycled_peak,recycled_area_fifo,peakfinding,peakdata_stream}.vhd \
    "$hdl"/{uem_raw_readout,event_module,streampkt,add8,ipheader,txether,crc32}.vhd "$here/gmii_tb.vhd"
python3 -u "$here/verify.py" "$ghdl"
