#!/usr/bin/env bash
# Exercise the real acknowledged path, including the software recovery reset.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
hdl="$here/../../vivado_project/src/hdl"
simulator=${1:-ghdl}
if [[ $# -eq 3 && $simulator = ghdl && $2 = pipelined ]]; then
    mkdir -- "$3"
    traces=$(cd -- "$3" && pwd)
elif [[ $# -gt 2 || ( $# -eq 2 && $2 != raw4 ) ]]; then
    echo "usage: $0 [ghdl|nvc] [raw4] or $0 ghdl pipelined NEW_TRACE_DIR" >&2
    exit 2
fi
case $simulator in
    ghdl) compiler=$(command -v "${GHDL:-ghdl}") ;;
    nvc)  compiler=$(command -v "${NVC:-nvc}") ;;
    *) echo "usage: $0 [ghdl|nvc] [raw4]" >&2; exit 2 ;;
esac
work=$(mktemp -d "${TMPDIR:-/tmp}/uem-recovery.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"
"$compiler" --version
analyze() {
    local lib=$1
    shift
    if [[ $simulator == ghdl ]]; then
        "$compiler" -a --std=08 -frelaxed-rules --work="$lib" "$@"
    else
        "$compiler" --std=2008 -L "$work" --work="$lib" -a "$@"
    fi
}
simulate() {
    if [[ $simulator == ghdl ]]; then
        "$compiler" -r --std=08 -frelaxed-rules reader_tb "$@" --assert-level=error --ieee-asserts=disable-at-0
    else
        "$compiler" --std=2008 -L "$work" --ieee-warnings=off-at-0 -e "$@" reader_tb -r --exit-severity=error reader_tb
    fi
}
analyze unisim "$here/../sim_trigger/clock_model.vhd"
analyze common "$hdl/TextUtil.vhd"
analyze hep337dev "$hdl"/{iobus,fmc228,adc_spi,lmk_spi,hmc_spi}.vhd \
    "$here/jesd_model.vhd" "$here/../sim_udp/fifo_models.vhd" \
    "$hdl"/{adc_trigger,sumarea_module,event_module,uem_readout_control,uem_stream_adc,uem_acquisition_settings,replay_presets,uem_replay_ram,uem_raw_readout,lfsr_n,gbe_stream_buffer}.vhd \
    "$hdl"/{recycled_peak,recycled_area_fifo,peakfinding,peakdata_stream,fmc228_interface}.vhd
if [[ ${2:-} = pipelined ]]; then
    analyze hep337dev "$here/../sim_link/fifo_observer.vhd"
fi
analyze work "$here/reader_tb.vhd" "$here/reset_edges_tb.vhd"

if [[ $simulator == ghdl ]]; then
    "$compiler" -r --std=08 -frelaxed-rules reset_edges_tb --assert-level=error > reset.log 2>&1 ||
        { cat reset.log; exit 1; }
else
    "$compiler" --std=2008 -L "$work" -e reset_edges_tb -r --exit-severity=error reset_edges_tb > reset.log 2>&1 ||
        { cat reset.log; exit 1; }
fi
grep -o 'Synchronous reset edges, .*' reset.log

run() {
    echo "Running $*"
    if ! simulate "$@" > trial.log 2>&1; then
        cat trial.log
        exit 1
    fi
    # The ADC sample pipeline fills on the first four edges under reset.
    if grep -i 'warning' trial.log | grep -Ev '(@|Warning: )(2|6|10|14)ns([+][0-9]+)?:.*NUMERIC_STD\."<'; then
        exit 1
    fi
    grep -o 'PASS .*' trial.log
}

if [[ ${2:-} = pipelined ]]; then
    # Interrupt a partial packet and rearm after both short and long delays.
    # A one-tick gate avoids the legacy detector's pulse-shape fixture.
    for phase in 500 1500 2500 3500 4500 5500 6500 7500; do
        for delay in 20 200; do
            run -guse_recycled_v2=true -ggate_ticks=1 -gquota=1 -gscenario=partial \
                -greset_offset=5 "-gphase_ps=$phase" "-gretrigger_ns=$delay"
            cp trial.log "$traces/$delay-$phase.log"
        done
    done
    exit 0
fi

# Interrupt capture and each of the four channel blocks. Check the canceled
# packet releases its credits and leaves no samples in the next event.
raw4=(-ginclude_buffer=true -graw4=true -graw_groups=128)
run "${raw4[@]}" -gscenario=zero -gquota=1
run "${raw4[@]}" -gscenario=acquiring
for bank in 0 1 2 3; do
    run "${raw4[@]}" -gscenario=partial "-greset_bank=$bank"
done
if [[ ${2:-} = raw4 ]]; then exit 0; fi

# Repeat the overlap, missed-done, and quota residue cases across GMII phase.
for phase in 500 1500 2500 3500 4500 5500 6500 7500; do
    for ticks in 1 1023 1024; do
        run "-gphase_ps=$phase" "-ggate_ticks=$ticks"
    done
    run "-gphase_ps=$phase" -gscenario=partial -gquota=50
    run "-gphase_ps=$phase" -gscenario=partial -greset_offset=5 -gretrigger_ns=20
    run "-gphase_ps=$phase" -gscenario=zero -gquota=1
    run "-gphase_ps=$phase" -gscenario=control -gquota=1
done

# Stop retirement and check every buffer credit and the first descriptor.
run -ginclude_buffer=true
run -ginclude_buffer=true -gscenario=acquiring
run -ginclude_buffer=true -gscenario=zero -gquota=1 -graw_groups=128
run -ginclude_buffer=true -gscenario=partial -greset_offset=0
run -ginclude_buffer=true -gscenario=partial -greset_offset=12
# Reset on either side of publication. The two-stage GMII synchronizer
# delays assertion by two clocks. Also retain both previous test offsets.
run -ginclude_buffer=true -gscenario=partial -greset_offset=142
run -ginclude_buffer=true -gscenario=committed -greset_offset=143 -gretained=1
run -ginclude_buffer=true -gscenario=committed -greset_offset=144 -gretained=1
run -ginclude_buffer=true -gscenario=committed -greset_offset=145 -gretained=1
# One subevent was already published when the second was interrupted.
run -ginclude_buffer=true -gscenario=partial -gnsub=5 -greset_offset=155 -gretained=1
run -ginclude_buffer=true -gscenario=partial -ggate_ticks=25000 -gquota=50 -gnsub=5
run -ginclude_buffer=true -gscenario=partial -ggate_ticks=25000 -gquota=50 -gnsub=5 -graw_groups=192 -greset_offset=50
