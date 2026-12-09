# Run from the disposable project copy made by vendor.py.
set reports [file normalize [lindex $argv 0]]
open_project mu2e_UEM_firmware.xpr
if {[get_property PART [current_project]] ne "xc7k420tffg1156-2"} { error "unexpected target part" }
if {[get_property TOP [get_filesets sources_1]] ne "top_fmc228_pcie"} { error "unexpected top" }
update_compile_order -fileset sources_1
report_ip_status -file $reports/ip_status.rpt
set ips [get_ips]
if {![llength $ips]} { error "no managed IP" }
foreach ip $ips {
    if {[get_property IS_LOCKED $ip]} { error "locked IP: $ip" }
}
# Rebuild the managed output products before launching the design runs.
reset_target all $ips
generate_target all $ips
reset_run synth_1
proc require_run {run step} {
    wait_on_run $run
    set status [get_property STATUS [get_runs $run]]
    puts "$run: $status"
    if {![string match "$step Complete!*" $status]} { error "$run did not complete $step" }
}
launch_runs synth_1
require_run synth_1 synth_design
launch_runs impl_1 -to_step write_bitstream
require_run impl_1 write_bitstream
open_run impl_1
report_route_status -file $reports/route_status.rpt
report_timing_summary -report_unconstrained -file $reports/timing.rpt
report_utilization -file $reports/utilization.rpt
report_clock_interaction -file $reports/clock_interaction.rpt
report_cdc -details -file $reports/cdc.rpt
report_drc -file $reports/drc.rpt
set severe [get_drc_violations -quiet -filter {SEVERITY == "Error" || SEVERITY == "Critical Warning"}]
if {[llength $severe]} { error "routed DRC: $severe" }
set marker [open $reports/build_complete w]
puts $marker "write_bitstream and routed reports complete"
close $marker
