# Run inside the freshly staged output from build.py. All managed IP is expendable here.
proc expect {object property expected} {
    if {[llength $object] != 1} { error "expected one object for $property, found '$object'" }
    set actual [get_property $property $object]
    if {$actual ne $expected} { error "$object $property: expected '$expected', got '$actual'" }
}

proc check_run {run step} {
    wait_on_run $run
    set status [get_property STATUS [get_runs $run]]
    # A routed run with negative slack still has a DCP to report and audit.
    if {$step eq "route_design" && $status eq "$step Complete, Failed Timing!"} { return }
    if {![string match "$step Complete!*" $status]} { error "$run ended with '$status'" }
}

proc build {python mode} {
    if {[version -short] ne "2025.2"} { error "this flow requires Vivado 2025.2" }
    if {$mode ni {native retained gtx}} { error "unknown JESD mode '$mode'" }
    set out [pwd]
    set reports $out/reports
    set part xc7k420tffg1156-2
    set top top_fmc228_pcie
    create_project uem $out/project -part $part
    set project [current_project]
    set_property target_language VHDL $project
    set_property default_lib xil_defaultlib $project
    set_property XPM_LIBRARIES XPM_MEMORY $project
    config_ip_cache -disable_cache
    set design [get_filesets sources_1]
    # v31.0.1 GTX candidate 6b24779d retains the v29.14 register interface.
    set id [expr {$mode eq "gtx" ? 1797552029 : 1797535646}]
    set_property generic "experimental_gate_ack=true uem_build_id=$id use_recycled_v2=true use_sample_replay=true" $design
    set constraint_set [get_filesets constrs_1]
    set synth [get_runs synth_1]
    set impl [get_runs impl_1]
    set_property strategy Flow_PerfOptimized_high $synth
    set_property strategy {Vivado Implementation Defaults} $impl
    # Preserve the legacy run arguments where this release exposes them.
    foreach {arg value} {FSM_EXTRACTION one_hot RESOURCE_SHARING off KEEP_EQUIVALENT_REGISTERS 1
                         SHREG_MIN_SIZE 5 NO_LC 1 FANOUT_LIMIT 400} {
        set prop STEPS.SYNTH_DESIGN.ARGS.$arg
        if {$prop in [list_property $synth]} {
            set_property $prop $value $synth
        } else {
            puts "Legacy synthesis argument unavailable in this release: $arg = $value"
        }
    }
    foreach step {OPT_DESIGN WRITE_BITSTREAM} {
        set prop STEPS.$step.ARGS.VERBOSE
        if {$prop in [list_property $impl]} { set_property $prop 1 $impl }
    }
    expect $project PART $part
    expect $synth CONSTRSET constrs_1
    expect $impl CONSTRSET constrs_1

    set manifest [open $out/inputs.tsv r]
    set inputs [split [string trimright [read $manifest] "\n"] "\n"]
    close $manifest
    set ip_names {}
    set inventory [open $reports/files.tsv w]
    foreach row $inputs {
        lassign [split $row "\t"] role library rel sha
        set path [file normalize $out/src/$rel]
        set fileset $design
        if {$role eq "xdc"} { set fileset $constraint_set }
        add_files -fileset $fileset -norecurse [list $path]
        set f [get_files -all [list $path]]
        expect $f NAME $path
        switch -- $role {
            vhdl {
                set_property library $library $f
                expect $f LIBRARY $library
                expect $f FILE_TYPE VHDL
            }
            xdc {
                foreach stage {synthesis implementation} {
                    if {$stage ni [get_property USED_IN $f]} { error "$rel disabled for $stage" }
                }
            }
            elf {
                set_property USED_IN implementation $f
                set_property SCOPED_TO_REF microblaze_mcs_0 $f
                set_property SCOPED_TO_CELLS U0/microblaze_I $f
                expect $f SCOPED_TO_REF microblaze_mcs_0
                expect $f SCOPED_TO_CELLS U0/microblaze_I
                expect $f USED_IN implementation
                report_property -file $reports/monitor-file.rpt $f
            }
            ip { lappend ip_names [file rootname [file tail $path]] }
            coe {}
            default { error "unknown input role $role" }
        }
        puts $inventory [join [list $rel [get_property FILE_TYPE $f] [get_property LIBRARY $f] [get_property USED_IN $f]] "\t"]
    }
    close $inventory
    set_property top $top $design
    expect $design TOP $top
    if {[lsort $ip_names] ne [lsort [get_property NAME [get_ips]]]} { error "direct IP inventory changed" }
    if {$mode eq "gtx"} {
        if {[lsort $ip_names] ne {fifo_generator_0 gig_ethernet_pcs_pma_0 microblaze_mcs_0 peakhigh_fifo sumarea_fifo}} {
            error "unexpected non-GTX IP selection"
        }
        source $out/wizard.tcl
        lappend ip_names uem_gtx_rx
    }
    report_property -file $reports/project.rpt $project
    report_property -all -file $reports/synth-run.rpt $synth
    report_property -all -file $reports/impl-run.rpt $impl
    report_ip_status -file $reports/ip-before.rpt

    set failures {}
    set managed {}
    foreach name $ip_names {
        set ip [get_ips $name]
        if {$mode eq "gtx" && $name eq "uem_gtx_rx"} {
            # wizard.tcl already verified the customization and generated it.
            expect $ip IPDEF xilinx.com:ip:gtwizard:3.6
        } elseif {$mode eq "retained" && $name eq "jesd204_phy_1"} {
            # Keep XCI and its scoped constraints together with its original OOC DCP.
            set xci [get_files -all [list [get_property IP_FILE $ip]]]
            set products [get_files -all -quiet -of_objects $xci]
            set retained_dcps {}
            foreach f $products {
                if {[file tail $f] eq "$name.dcp"} { lappend retained_dcps [get_property NAME $f] }
            }
            if {[llength $retained_dcps] != 1} { lappend failures "$name: expected one DCP attached to $xci" }
        } else {
            if {[catch {
                if {[get_property IS_LOCKED $ip] || [llength [get_property UPGRADE_VERSIONS $ip]]} {
                    upgrade_ip -log $reports/$name-upgrade.log $ip
                }
                set ip [get_ips $name]
                if {[get_property IS_LOCKED $ip]} { error "still locked after upgrade" }
                if {$name eq "gig_ethernet_pcs_pma_0" && [get_property CONFIG.RxGmiiClkSrc $ip] ne "TXOUTCLK"} {
                    set_property CONFIG.RxGmiiClkSrc TXOUTCLK $ip
                }
                if {$name in {fifo_generator_0 peakhigh_fifo sumarea_fifo}} {
                    # FIFO Generator 13.2 changes this default, including reset latency.
                    set_property CONFIG.Enable_Safety_Circuit false $ip
                }
            } why]} { lappend failures "$name: $why" }
            lappend managed $name
        }
        set ip [get_ips $name]
        set fp [open $reports/$name.tsv w]
        if {$mode eq "retained" && $name eq "jesd204_phy_1"} {
            puts $fp "RETAINED_DCP\t\"[string map [list {"} {""}] [lindex $retained_dcps 0]]\""
        }
        foreach p [concat {IP_FILE IPDEF IS_LOCKED} [lsearch -all -inline -nocase -glob [list_property $ip] CONFIG.*]] {
            set value [string map [list {"} {""}] [get_property $p $ip]]
            puts $fp "$p\t\"$value\""
        }
        close $fp
    }
    report_ip_status -file $reports/ip-after.rpt
    report_ip_status -license_status -file $reports/ip-licenses.rpt
    # Run even after a failed upgrade. Preserve evidence for the other cores.
    if {[catch {exec $python -I $out/audit_ip.py $mode 2>@1} why]} { lappend failures $why }
    if {[llength $failures]} { error "IP migration incomplete:\n[join $failures \n]" }

    foreach name $managed { generate_target all [get_ips $name] }
    # No active instance requests this FIFO's synthesis run. The XSim
    # regression still exercises the exact audited IP in both model forms.
    if {$mode eq "gtx"} {
        create_ip_run [get_files -all $out/src/ip/fifo_generator_0/fifo_generator_0.xci]
        launch_runs fifo_generator_0_synth_1 -jobs 1
        check_run fifo_generator_0_synth_1 synth_design
    }
    update_compile_order -fileset sources_1
    report_compile_order -sources -used_in synthesis -file $reports/source-order.rpt
    report_compile_order -constraints -used_in implementation -file $reports/constraint-order.rpt
    if {$mode eq "gtx"} {
        foreach f [get_files -all] {
            if {[string match -nocase */ip/jesd* $f] || [string match -nocase *jesd204_phy_1.dcp $f]} {
                error "Unexpected legacy JESD product: $f"
            }
        }
    }
    launch_runs synth_1 -jobs 1
    check_run synth_1 synth_design
    implement $out $reports $top $mode
}

proc implement {out reports top mode} {
    set fp [open $reports/implementation-inputs.rpt w]
    foreach f [lsort [get_files -all -filter {USED_IN_IMPLEMENTATION == 1}]] {
        puts $fp $f
    }
    close $fp
    report_ip_status -license_status -file $reports/ip-product-licenses.rpt
    launch_runs impl_1 -to_step route_design -jobs 1
    check_run impl_1 route_design
    open_run impl_1
    # v31 GTX only. Increase setup pressure during the post-route pass, then
    # restore the original jitter-only requirement before signoff.
    if {$mode eq "gtx"} {
        set adc [get_clocks fmc228_dclkout0_p]
        if {[llength $adc] != 1 || [get_property PERIOD $adc] != 4.0} {error "expected 4 ns ADC clock"}
        set query [list get_timing_paths -from $adc -to $adc -delay_type max -max_paths 1]
        set p [{*}$query]
        if {[get_property UNCERTAINTY $p] != 0.035} {error "unexpected initial ADC uncertainty"}
        set baseline [get_property SLACK $p]
        report_timing_summary -file $reports/before-post-route-opt.rpt
        set_clock_uncertainty -setup -from $adc -to $adc 0.150
        if {abs($baseline - [get_property SLACK [{*}$query]] - 0.150) > 0.0011} {
            error "unexpected ADC setup target"
        }
        report_timing_summary -file $reports/margin-target.rpt
        phys_opt_design -placement_opt -routing_opt -critical_cell_opt -restruct_opt -critical_pin_opt
        set optimized [get_property SLACK [{*}$query]]
        set_clock_uncertainty -setup -from $adc -to $adc 0.0
        set p [{*}$query]
        if {[get_property REQUIREMENT $p] != 4.0 || [get_property UNCERTAINTY $p] != 0.035 ||
            abs([get_property SLACK $p] - $optimized - 0.150) > 0.0011} {
            error "ADC timing not restored"
        }
        report_bus_skew -file $reports/bus-skew.rpt
    } elseif {[llength [get_timing_paths -quiet -delay_type max -max_paths 1 -slack_lesser_than 0]]} {
        report_timing_summary -file $reports/before-post-route-opt.rpt
        phys_opt_design -directive Explore
    }
    report_route_status -file $reports/route.rpt
    report_timing_summary -report_unconstrained -file $reports/timing.rpt
    report_clock_interaction -file $reports/clock-interaction.rpt
    report_clocks -file $reports/clocks.rpt
    report_cdc -details -file $reports/cdc.rpt
    report_exceptions -coverage -file $reports/exceptions.rpt
    report_utilization -hierarchical -file $reports/utilization.rpt
    report_drc -file $reports/drc.rpt
    report_methodology -file $reports/methodology.rpt
    report_io -file $reports/io.rpt
    if {$mode eq "gtx"} {
        source $out/check_receivers.tcl
        check_receivers
        check_timing $reports/timing.rpt
        set fp [open $reports/cdc.rpt]
        while {[gets $fp row] >= 0} {
            if {[regexp {CDC-[0-9]+ +Critical .*/(jesd204_phy_imp/|cgs_control/|cgs_reset_sync/|replay_gen[./])} $row]} {
                error "Critical receiver or replay crossing: $row"
            }
        }
        close $fp
    }
    write_mem_info $reports/monitor.mmi
    set channels [get_cells -hier -filter {REF_NAME == GTXE2_CHANNEL}]
    set fp [open $reports/gt-channels.txt w]
    puts $fp [join $channels "\n"]
    close $fp
    if {[llength $channels] != 9} { error "expected 8 JESD GTX channels and 1 PCS/PMA GTX" }
    if {![report_route_status -boolean_check ROUTED_FULLY] || [report_route_status -boolean_check ERRORS_IN_ROUTES]} {
        error "incomplete or erroneous routing"
    }
    if {[llength [get_drc_violations -quiet -filter {SEVERITY == "Error" || SEVERITY == "Critical Warning"}]]} {
        error "review routed DRC violations in reports/drc.rpt"
    }
    # Write the same in-memory design that passed the checks above.
    write_checkpoint $out/${top}_routed.dcp
    write_bitstream $out/$top.bit
    close_design
    set fp [open $reports/bitstream-complete w]
    puts $fp "Vivado [version -short], JESD $mode"
    close $fp
    close_project
}

if {[catch {build {*}$argv} message options]} {
    puts stderr [dict get $options -errorinfo]
    exit 1
}
exit 0
