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

# The legacy readers decrement an unused, constrained integer below zero.
# Discard only the dead decrements in scratch copies. Model the request
# flops' zero power-up before the first edge. No packet FIFO, formatter,
# RAW1, serializer, IP or Ethernet RTL is rewritten for this simulation.
for file in peakfinding peakdata_stream; do
    sed -E "/^ +count <= count - ?1;/d; s/(outreq[0-3] : out std_logic);/\\1 := '0';/" \
        "$hdl/$file.vhd" > "$file.vhd"
done

"$ghdl" -a "${args[@]}" "$here/fifo_models.vhd" peakfinding.vhd peakdata_stream.vhd \
    "$hdl"/{uem_raw_readout,event_module,streampkt,add8,ipheader,txether,crc32}.vhd "$here/gmii_tb.vhd"
python3 -u "$here/verify.py" "$ghdl"
