#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
python3 -B "$here/../../build.py" --gtx --retarget-pcs-clock --prepare-only "$out/stage"
hdl="$out/stage/src/hdl"
cd "$out"
rtl=("$here/pll_fixture.vhd" "$hdl"/{jesd204_phy_1,uem_cgs,lfsr_n,ilas,jesd204_adc}.vhd
     "$here"/{tb_phy,tb_adc}.vhd)
case ${1:-ghdl} in
    ghdl)
        sim=${GHDL:-ghdl}
        "$sim" -a --std=08 --work=xil_defaultlib "$here/gt_fixture.vhd"
        "$sim" -a --std=08 --work=hep337dev "${rtl[@]}"
        for tb in tb_phy tb_adc; do
            "$sim" -r --std=08 --work=hep337dev "$tb" --assert-level=error
        done
        ;;
    nvc)
        sim=${NVC:-nvc}
        "$sim" --std=2008 -L "$out" --work=xil_defaultlib -a "$here/gt_fixture.vhd"
        "$sim" --std=2008 -L "$out" --work=hep337dev -a "${rtl[@]}"
        for tb in tb_phy tb_adc; do
            "$sim" --std=2008 -L "$out" --work=hep337dev -e "$tb" -r --exit-severity=error "$tb"
        done
        ;;
    *) echo 'usage: run.sh [ghdl|nvc]' >&2; exit 2 ;;
esac
