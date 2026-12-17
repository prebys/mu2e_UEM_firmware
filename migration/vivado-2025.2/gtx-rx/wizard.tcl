# RX only. Let the board provide the reference and user clocks. Lane 0's
# RX startup FSM owns QPLLRESET, with one external GTXE2_COMMON per ADC.
if {[version -short] ne "2025.2" || [get_property PART [current_project]] ne "xc7k420tffg1156-2"} {
    error "UEM GTX requires Vivado 2025.2 and xc7k420tffg1156-2"
}
set def [get_ipdefs xilinx.com:ip:gtwizard:3.6]
if {[llength $def] != 1 || [get_property CORE_REVISION $def] ne "18"} {
    error "Expected 7 Series Transceivers Wizard 3.6 Rev 18"
}
create_ip -name gtwizard -vendor xilinx.com -library ip -version 3.6 -module_name uem_gtx_rx
set gt [get_ips uem_gtx_rx]
set_property -dict {
    CONFIG.identical_protocol_file JESD204
    CONFIG.identical_val_no_tx true
    CONFIG.identical_val_rx_line_rate 10
    CONFIG.identical_val_rx_reference_clock 250.000
    CONFIG.gt_val_rx_pll QPLL
    CONFIG.gt0_usesharedlogic 0
    CONFIG.gt0_val_align_comma_word Four_Byte_Boundaries
    CONFIG.gt0_val_port_cpllpd true
    CONFIG.gt_val_drp true
    CONFIG.gt0_val_drp_clock 100.0
    CONFIG.gt0_val true
    CONFIG.gt1_val true
    CONFIG.gt2_val true
    CONFIG.gt3_val true
    CONFIG.gt0_val_rx_refclk REFCLK0_Q0
    CONFIG.gt1_val_rx_refclk REFCLK0_Q0
    CONFIG.gt2_val_rx_refclk REFCLK0_Q0
    CONFIG.gt3_val_rx_refclk REFCLK0_Q0
} $gt
report_property -all -file reports/wizard.rpt $gt
if {[get_property IS_LOCKED $gt] || [get_property IPDEF $gt] ne $def} {
    error "Unexpected or locked Wizard"
}
foreach {key expected} {
    identical_config true identical_protocol_file JESD204 gt0_usesharedlogic 0
    gt0_val_no_rx false gt0_val_no_tx true gt_val_rx_pll QPLL
    gt0_val_rx_line_rate 10 gt0_val_rx_reference_clock 250.000
    gt0_val_rx_data_width 32 gt0_val_rx_int_datawidth 40 gt0_val_decoding 8B/10B
    gt0_val_rxbuf_en true gt0_val_cb false gt0_val_cc false gt0_val_dfe_mode LPM-Auto
    gt0_val_qpll_fbdiv 40 gt0_val_qpll_refclk_div 1 gt0_val_drp_clock 100.0
    gt0_val_align_comma_word Four_Byte_Boundaries gt0_val_comma_preset K28.5
    gt0_val_align_mcomma_det true gt0_val_align_pcomma_det true
    gt0_val_align_mcomma_value 1010000011 gt0_val_align_pcomma_value 0101111100
} {
    set actual [get_property CONFIG.$key $gt]
    if {$actual ne $expected} { error "Wizard $key expected $expected, got $actual" }
}
set lanes {}
foreach prop [lsort [list_property $gt]] {
    if {[regexp {^CONFIG.gt([0-9]+)_val$} $prop -> lane] && [get_property $prop $gt]} {
        lappend lanes $lane
        if {[get_property CONFIG.gt${lane}_val_rx_refclk $gt] ne "REFCLK0_Q0"} {
            error "Unexpected lane $lane reference clock"
        }
    }
}
if {$lanes ne {0 1 2 3}} { error "Unexpected Wizard lanes $lanes" }
# Compile the generated VHDL with the wrapper for direct entity binding.
set_property generate_synth_checkpoint false [get_files [get_property IP_FILE $gt]]
generate_target all $gt
