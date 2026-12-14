#!/usr/bin/env bash
# Offline settings unit tests. Set GHDL or NVC to select a specific executable.
# Run both simulators when available, or name one with "run.sh ghdl" or "run.sh nvc".
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
source_file="$here/../../vivado_project/src/hdl/uem_acquisition_settings.vhd"
work=$(mktemp -d "${TMPDIR:-/tmp}/uem-settings.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

trial() {
    local scenario=$1 adc=$2 readout=$3 half=$4
    local args=("-gscenario=$scenario" "-gadc_phase_ps=$adc"
                "-greadout_phase_ps=$readout" "-gadc_half_ps=$half")
    printf '%s %s ADC phase %s ps GMII phase %s ps ADC half-period %s ps\n' \
        "$sim" "$scenario" "$adc" "$readout" "$half"
    if [[ $sim = ghdl ]]; then
        "$tool" -r --std=08 settings_tb "${args[@]}" --assert-level=error
    else
        "$tool" --std=2008 -e "${args[@]}" settings_tb -r --exit-severity=error
    fi
}

run_suite() (
    local sim=$1 tool=$2 adc readout half scenario
    mkdir "$work/$sim"
    cd "$work/$sim"
    "$tool" --version
    if [[ $sim = ghdl ]]; then
        "$tool" -a --std=08 "$source_file" "$here/settings_tb.vhd"
    else
        "$tool" --std=2008 -a "$source_file" "$here/settings_tb.vhd"
    fi
    trial limits 500 500 2000
    # Sweep both phases, then test simultaneous edges, either side of
    # coincidence and frequency drift. Each race tests 48 offsets per gate.
    while read -r adc readout half; do
        for scenario in race busy held pending stall reset latest w1c dominance; do
            trial "$scenario" "$adc" "$readout" "$half"
        done
    done <<'PHASES'
500 500 2000
1000 1500 2000
1500 2500 2000
2000 3500 2000
2500 4500 2000
3000 5500 2000
3500 6500 2000
4000 7500 2000
4999 5001 2000
5000 5000 2000
5001 4999 2000
250 7750 1999
3750 250 2001
PHASES
)

mode=${1:-auto}
if [[ $mode != auto && $mode != ghdl && $mode != nvc ]]; then
    echo "Usage: $0 [ghdl|nvc]" >&2
    exit 2
fi
ran=0
for engine in ghdl nvc; do
    if [[ $mode != auto && $mode != "$engine" ]]; then continue; fi
    if [[ $engine = ghdl ]]; then requested=${GHDL:-ghdl}; else requested=${NVC:-nvc}; fi
    if executable=$(command -v "$requested"); then
        if [[ $executable != /* ]]; then executable="$PWD/$executable"; fi
        run_suite "$engine" "$executable"
        ran=1
    elif [[ $mode != auto || $requested != "$engine" ]]; then
        echo "Missing simulator $requested" >&2
        exit 1
    fi
done
if [[ $ran = 0 ]]; then
    echo "Install GHDL or NVC to run the settings tests." >&2
    exit 1
fi
