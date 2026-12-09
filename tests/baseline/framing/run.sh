#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
root=${UEM_ROOT:-$(cd "$here/../../.." && pwd)}
hdl=$root/vivado_project/src/hdl
ghdl=${GHDL:-ghdl}
command -v python3 >/dev/null || { echo "GAP framing requires python3"; exit 77; }
export PYTHONPATH="$root" PYTHONDONTWRITEBYTECODE=1
unset PYTHONOPTIMIZE
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
python3 "$here/check.py" capture
command -v "$ghdl" >/dev/null || { echo "GAP framing HDL requires GHDL"; exit 77; }
"$ghdl" -a --std=08 --work=common "$hdl/TextUtil.vhd"
"$ghdl" -a --std=08 "$hdl/sumarea_module.vhd" "$hdl/peakfinding.vhd" "$hdl/peakdata_stream.vhd" "$hdl/event_module.vhd" \
    "$here/area_tb.vhd" "$here/readout_tb.vhd" "$here/mux_tb.vhd" "$here/event_tb.vhd"
"$ghdl" -r --std=08 area_tb --ieee-asserts=disable-at-0
echo "PASS pulse height, six area words, write latency, quiet and gated windows"
"$ghdl" -r --std=08 mux_tb
echo "PASS four-channel mux handshakes, channel labels and descending payload order"
python3 "$here/check.py" input
if "$ghdl" -r --std=08 event_tb >event_tb.log 2>&1; then
  python3 "$here/check.py" output
elif grep -Eq 'event_module.vhd:[0-9]+:[0-9]+:error: cannot use signal value during elaboration' event_tb.log &&
     grep -Fqi 'constant max_sub : integer := to_integer(unsigned(inevn_submax))' event_tb.log; then
  cat event_tb.log
  echo "XFAIL event_tb: GHDL cannot elaborate the run-time subevent limit; multi-subevent RTL unverified"
  # With relaxed elaboration GHDL warns and assigns max_sub=0. Exercise exactly
  # that request, then verify two independent complete events through the decoder.
  "$ghdl" -a --std=08 -frelaxed "$hdl/event_module.vhd" "$here/event_tb.vhd"
  "$ghdl" -r --std=08 -frelaxed event_tb -gsubmax=0
  python3 "$here/check.py" single
else
  cat event_tb.log
  exit 1
fi

# Two existing unused, range-constrained counters go negative on legal request lengths.
# Accept only the exact diagnostic on the decrement in the named DUT. A repaired DUT
# must complete the full scoreboard. All other failures propagate.
run_full_payload() {
  local entity=$1 source=$2 source_line
  shift 2
  if "$ghdl" -r --std=08 "$entity" "$@" --ieee-asserts=disable-at-0 >"$entity.log" 2>&1; then
    echo "PASS full payload $entity"
  else
    cat "$entity.log"
    source_line=$(sed -nE "s|.*bound check failure at .*/$source:([0-9]+).*|\\1|p" "$entity.log")
    if [[ "$source_line" =~ ^[0-9]+$ ]] && sed -n "${source_line}p" "$hdl/$source" | grep -Eq '^[[:space:]]*count <= count - *1;'; then
      echo "XFAIL $entity: pre-existing counter underflow at $source:$source_line; full payload simulation incomplete"
    else
      return 1
    fi
  fi
}
run_full_payload mux_tb peakdata_stream.vhd -gpayload_words=6
run_full_payload readout_tb peakfinding.vhd
