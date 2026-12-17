#!/bin/bash
set -euo pipefail
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --rtl-only ) ]]; then
    echo "usage: $0 [--rtl-only]" >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
hdl="$here/../../vivado_project/src/hdl"
work=$(mktemp -d "${TMPDIR:-/tmp}/uem-ram.XXXXXXXX")
echo "$work"
cd "$work"
ghdl=${GHDL:-ghdl}
cp "$here"/{input.txt,expected.json} .
python3 -IB - <<'PY'
import random, struct, zlib
with open('custom.txt','w') as output:
    image = random.Random(2913).randbytes(1024)
    print(f'{zlib.crc32(image):08x}', file=output)
    for word, in struct.iter_unpack('<Q',image):
        print(f'{word:016x}', file=output)
PY
sources=("$hdl/uem_replay_ram.vhd")
if [[ $# -eq 0 ]]; then
    "$ghdl" -a --std=93 "$hdl"/{replay_presets,uem_replay_ram}.vhd
    "$ghdl" synth --std=93 --no-formal uem_replay_ram > mapped.vhd
    sources+=("$work/mapped.vhd")
fi
for source in "${sources[@]}"; do
    mkdir "$(basename "$source" .vhd)"
    cd "$(basename "$source" .vhd)"
    cp ../{custom,input}.txt .
    files=("$hdl/replay_presets.vhd" "$source" "$hdl"/{adc_trigger,recycled_peak}.vhd "$here/replay_tb.vhd")
    if [[ $source == "$work/mapped.vhd" ]]; then
        # GHDL mcode 5.0.1 crashes elaborating its own dual-clock RAM netlist.
        "${NVC:-nvc}" -M 128m --std=2008 --ieee-warnings=off-at-0 -a "${files[@]}" -e replay_tb \
            -r replay_tb --stop-time=500us --exit-severity=error 2>&1 |tee sim.log
    else
        "$ghdl" -a --std=08 "${files[@]}"
        "$ghdl" -r --std=08 replay_tb --assert-level=error --stop-time=500us 2>&1 |tee sim.log
    fi
    grep -q 'PASS 2048' sim.log
    cp ../expected.json .
    python3 -IB "$here/check.py"
    cd ..
done
if [[ $# -eq 0 ]]; then
    cmp mapped/observed.txt uem_replay_ram/observed.txt
fi
