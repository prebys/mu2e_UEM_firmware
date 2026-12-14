#!/usr/bin/env bash
# Exercise the real acknowledged path, including the software recovery reset.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
hdl="$here/../../vivado_project/src/hdl"
ghdl=$(command -v "${GHDL:-ghdl}")
work=$(mktemp -d "${TMPDIR:-/tmp}/uem-recovery.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"
"$ghdl" --version
args=(--std=08 -frelaxed-rules)
"$ghdl" -a "${args[@]}" --work=unisim "$here/../sim_trigger/clock_model.vhd"
"$ghdl" -a "${args[@]}" --work=common "$hdl/TextUtil.vhd"
"$ghdl" -a "${args[@]}" --work=hep337dev "$hdl"/{iobus,fmc228,adc_spi,lmk_spi,hmc_spi}.vhd \
    "$here/jesd_model.vhd" "$here/../sim_udp/fifo_models.vhd" \
    "$hdl"/{adc_trigger,sumarea_module,event_module,uem_readout_control,uem_stream_adc,uem_acquisition_settings,uem_raw_readout,lfsr_n,gbe_stream_buffer}.vhd \
    "$hdl"/{peakfinding,peakdata_stream,fmc228_interface}.vhd
"$ghdl" -a "${args[@]}" "$here/reader_tb.vhd"

run() {
    echo "Running $*"
    if ! "$ghdl" -r "${args[@]}" reader_tb "$@" --assert-level=error --ieee-asserts=disable-at-0 > trial.log 2>&1; then
        cat trial.log
        exit 1
    fi
    # The ADC sample pipeline fills on the first four edges under reset.
    if grep -i 'assertion warning' trial.log | grep -Ev '@(2|6|10|14)ns:.*NUMERIC_STD\."<'; then
        exit 1
    fi
    grep 'PASS ' trial.log
}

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
# Reset after the last word, immediately before and after the publishing edge.
run -ginclude_buffer=true -gscenario=partial -greset_offset=144
run -ginclude_buffer=true -gscenario=committed -greset_offset=145 -gretained=1
# One subevent was already published when the second was interrupted.
run -ginclude_buffer=true -gscenario=partial -gnsub=5 -greset_offset=155 -gretained=1
run -ginclude_buffer=true -gscenario=partial -ggate_ticks=25000 -gquota=50 -gnsub=5
run -ginclude_buffer=true -gscenario=partial -ggate_ticks=25000 -gquota=50 -gnsub=5 -graw_groups=192 -greset_offset=50
