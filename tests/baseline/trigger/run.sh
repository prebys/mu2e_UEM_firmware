#!/usr/bin/env bash
set -eu
here=$(cd -- "$(dirname -- "$0")" && pwd)
root=${UEM_ROOT:-$(cd "$here/../../.." && pwd)}
ghdl=${GHDL:-ghdl}
if ! command -v "$ghdl" >/dev/null; then
    echo "GAP: GHDL executable unavailable: $ghdl" >&2
    exit 77
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
hdl="$root/vivado_project/src/hdl"
python3 "$here/sample_stage.py" "$hdl" > stage.vhd
"$ghdl" -a --std=08 "$hdl/adc_trigger.vhd" "$here/adc_trigger_tb.vhd" stage.vhd "$here/cdc_tb.vhd"
"$ghdl" --elab-run --std=08 adc_trigger_baseline_tb --assert-level=error
for phase in 300 1300 2300 3300; do
    "$ghdl" --elab-run --std=08 trigger_cdc_tb "-gphase_ps=$phase" --assert-level=error
done

# event_module declares max_sub from an input port. Relax GHDL elaboration
# rules for this original RTL and hold the single-subevent configuration fixed.
"$ghdl" -a --std=08 -frelaxed-rules "$hdl/event_module.vhd" "$here/handoff_tb.vhd"
{
    read -r header
    while IFS=, read -r period phase spacing expected; do
        "$ghdl" --elab-run --std=08 -frelaxed-rules handoff_tb \
            "-ggmii_period_ps=$period" "-gphase_ps=$phase" "-gspacing_ps=$spacing" \
            "-gexpected_readouts=$expected" --assert-level=error
    done
} < "$here/handoff.csv"

if [[ ${1:-} == --mutation ]]; then
    # Disable just external recognition in a scratch copy. An unrelated compiler
    # or simulator failure must never count as detecting the intended regression.
    python3 - "$hdl/adc_trigger.vhd" <<'PY'
from pathlib import Path
import sys

source = Path(sys.argv[1]).read_text()
target = "alg(7) := ext_trig and not mask(7);"
if source.count(target) != 1:
    sys.exit("Review the external-trigger mutation for this DUT revision")
Path("mutant.vhd").write_text(source.replace(target, "alg(7) := '0';"))
PY
    mkdir mutant
    "$ghdl" -a --std=08 --workdir=mutant mutant.vhd "$here/adc_trigger_tb.vhd"
    if "$ghdl" --elab-run --std=08 --workdir=mutant adc_trigger_baseline_tb --assert-level=error > mutant.log 2>&1; then
        echo 'FAIL: external trigger mutation escaped detection' >&2
        exit 1
    fi
    grep -F 'recognition counter mismatch fd=0 ext=1 mask=0' mutant.log
    echo 'PASS: missing external trigger was detected in the scratch copy'
fi
