proc check_clock {pin expected} {
    set actual [get_clocks -quiet -of_objects [get_pins $pin]]
    if {[llength $actual] != 1 || [get_property NAME $actual] ne $expected} {
        error "Expected $expected on $pin, found '$actual'"
    }
}

proc check_timing {path} {
    set fp [open $path]
    set report [read $fp]
    close $fp
    # The first row gives worst slack, total negative slack, failing and
    # total endpoints, in that order for setup, hold and pulse width.
    if {![regexp {WNS\(ns\)[^\n]+WPWS\(ns\)[^\n]*\n[- ]+\n([^\n]+)} $report -> row] ||
        [llength $row] != 12} { error "Missing overall timing summary in $path" }
    foreach {slack total failures endpoints} $row {
        if {![string is double -strict $slack] || $slack < 0 || $failures != 0 ||
            ![string is integer -strict $endpoints] || $endpoints < 1} {
            error "Missing or failing timing in $path: $row"
        }
    }
    puts "WNS [lindex $row 0] WHS [lindex $row 4] WPWS [lindex $row 8] ns"
}

proc check_receivers {} {
    set channels [get_cells -hier -filter {REF_NAME == GTXE2_CHANNEL}]
    set commons [get_cells -hier -filter {REF_NAME == GTXE2_COMMON}]
    set unresolved [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]
    if {[llength $channels] != 9 || [llength $unresolved]} {
        error "Expected eight RX channels plus Ethernet. Channels: $channels. Unresolved: $unresolved"
    }
    set evidence [open reports/gt-sites.tsv w]
    foreach c [concat $channels $commons] {
        puts $evidence "$c\t[get_property LOC $c]"
    }
    close $evidence
    foreach {name period} {fmc228_dclkout0_p 4.0 clk100mhz1_p 10.0} {
        set clk [get_clocks $name]
        if {[llength $clk] != 1 || [get_property PERIOD $clk] != $period} {
            error "Expected $period ns on $name"
        }
    }
    set buf [get_cells -hier -filter {REF_NAME == IBUFDS_GTE2 && LOC == IBUFDS_GTE2_X0Y12}]
    if {[llength $buf] != 1} { error "Expected F6/F5 MGTREFCLK0_117 buffer" }
    check_clock $buf/O fmc228_dclkout0_p
    set ref_net [get_nets -of_objects [get_pins $buf/O]]
    set ref_loads [get_pins -leaf -of_objects $ref_net -filter {DIRECTION == IN}]
    foreach adc {0 1} {
        set prefix "*jesd204_adc${adc}_imp/*"
        set qpll [lsearch -all -inline -glob $commons $prefix]
        set bank [expr {6 + $adc}]
        if {[llength $qpll] != 1 || [get_property LOC $qpll] ne "GTXE2_COMMON_X0Y$bank"} {
            error "Unexpected common for ADC $adc, see reports/gt-sites.tsv"
        }
        if {[lsearch -glob $ref_loads "$qpll/GT*REFCLK0"] < 0} {
            error "ADC $adc QPLL is not on the board reference. Found $ref_loads"
        }
        check_clock $qpll/QPLLLOCKDETCLK clk100mhz1_p
        foreach lane {0 1 2 3} {
            set cell [lsearch -all -inline -glob $channels "${prefix}gt${lane}_uem_gtx_rx_i/*"]
            set site GTXE2_CHANNEL_X0Y[expr {4*$bank + $lane}]
            if {[llength $cell] != 1 || [get_property LOC $cell] ne $site} {
                error "Expected ADC $adc lane $lane at $site, see reports/gt-sites.tsv"
            }
            check_clock $cell/DRPCLK clk100mhz1_p
            foreach pin {RXUSRCLK RXUSRCLK2} { check_clock $cell/$pin fmc228_dclkout0_p }
        }
    }
}
