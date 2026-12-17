#!/usr/bin/env bash
# Pass the generated IP directory and the staged src/hdl directory, in that order.
set -euo pipefail
gt=$(realpath "$1")
rtl=$(realpath "$2")
here=$(cd "$(dirname "$0")" && pwd)
tb=${3:-tb_serial}
# Trace mode samples the actual Wizard ports, including outputs normally open.
# It also enables the serial bench's post-startup disparity controls.
trace=${4:-off}
case $trace in
    off|trace) ;;
    *) echo 'Optional fourth argument must be trace' >&2; exit 2 ;;
esac
case $tb in
    tb_serial|tb_serial_adc) ;;
    *) echo 'Expected tb_serial or tb_serial_adc' >&2; exit 2 ;;
esac
mkdir "$tb-sim"
cd "$tb-sim"
xvhdl --work xil_defaultlib "$gt"/uem_gtx_rx/example_design/*.vhd \
    "$gt"/uem_gtx_rx_{gt,multi_gt,init}.vhd "$gt"/uem_gtx_rx.vhd
if [[ $trace == trace ]]; then
    python3 "$here/trace_phy.py" "$rtl/jesd204_phy_1.vhd" > traced.vhd
    xvhdl --2008 --work hep337dev "$rtl/uem_quad_pll.vhd" traced.vhd
else
    xvhdl --work hep337dev "$rtl"/{uem_quad_pll,jesd204_phy_1}.vhd
fi
xvhdl --work hep337dev "$rtl"/{uem_cgs,lfsr_n,ilas,jesd204_adc}.vhd
xvhdl --2008 --work hep337dev "$here/$tb.vhd"
xvlog --work xil_defaultlib "$XILINX_VIVADO/data/verilog/src/glbl.v"
top=$tb
if [[ $tb == tb_serial && $trace == trace ]]; then top=tb_disparity; fi
xelab -mt 2 -L xil_defaultlib -L unisims_ver -L unisim -L secureip \
    "hep337dev.$top" xil_defaultlib.glbl -s uem_serial
xsim uem_serial -runall | tee result.log
grep -q "PASS $tb " result.log
if [[ $trace == trace ]]; then grep -q 'TRACE ' result.log; fi
if [[ $top == tb_disparity ]]; then grep -q 'PASS tb_disparity ' result.log; fi
if [[ $tb == tb_serial_adc && $trace == trace ]]; then
    python3 "$here/check_cgs.py" result.log
fi
