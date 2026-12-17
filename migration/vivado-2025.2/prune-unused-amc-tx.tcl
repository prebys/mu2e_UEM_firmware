# 2016.2 trimmed these eight undriven ports. 2025.2 retains disabled OBUFTs.
# Check the complete connectivity before changing the post-opt design.
set ports [get_ports -regexp {amc_tx[4-7]_[np]}]
if {[llength $ports] != 8} { error "expected eight unused AMC TX outputs, found '$ports'" }
set cells {}
set nets {}
foreach port $ports {
    set net [get_nets -of_objects $port]
    set pin [get_pins -of_objects $net]
    set cell [get_cells -of_objects $pin]
    if {[get_property DIRECTION $port] ne "OUT" || [llength $net] != 1 ||
        [llength [get_ports -of_objects $net]] != 1 || [llength $pin] != 1 ||
        [get_property REF_PIN_NAME $pin] ne "O" || [get_property REF_NAME $cell] ne "OBUFT"} {
        error "unexpected connectivity on $port"
    }
    foreach {term expected} {I GROUND T POWER} {
        set driver [get_nets -of_objects [get_pins $cell/$term]]
        if {[llength $driver] != 1 || [get_property TYPE $driver] ne $expected} {
            error "$cell/$term must be tied to $expected"
        }
    }
    puts "Verified disabled $cell on $port"
    lappend cells $cell
    lappend nets $net
}
remove_cell $cells
foreach net $nets {
    set remaining [get_nets -quiet $net]
    if {[llength $remaining]} { remove_net $remaining }
}
remove_port $ports
if {[llength [get_ports -quiet -regexp {amc_tx[4-7]_[np]}]]} {error "unused TX ports remain"}
