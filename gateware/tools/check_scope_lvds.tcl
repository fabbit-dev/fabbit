# Run from gateware/ with Vivado in batch mode.
set out [file normalize [lindex $argv 0]]
read_verilog -sv {common/cdc/reset_sync.sv common/scope/scope_lvds_rx.sv}
read_xdc constraints/scope_lvds.xdc
synth_design -top scope_lvds_rx -part xc7a50tfgg484-1
opt_design
place_design
route_design
report_route_status -file $out/route.rpt
report_drc -file $out/drc.rpt
report_io -file $out/io.rpt
report_timing_summary -file $out/timing.rpt

# Characterize the routed receiver under hypothetical input windows.
# These offsets are a sweep, not ADC or PCB specifications.
set ports [get_ports {fclk_p data_p[*]}]
if {[llength $ports] != 9} { error "Expected nine positive DDR input ports" }
set clock [get_clocks scope_lclk]
set report [open $out/ddr-window.csv w]
puts $report "half_window_ns,setup_slack_ns,hold_slack_ns"
foreach half_window {0.00 0.10 0.20 0.30 0.40 0.50 0.60} {
    set min_delay [format %.3f [expr {2.666667 / 4.0 - $half_window}]]
    set max_delay [format %.3f [expr {2.666667 / 4.0 + $half_window}]]
    set_input_delay -clock $clock -min $min_delay $ports
    set_input_delay -clock $clock -min $min_delay -clock_fall -add_delay $ports
    set_input_delay -clock $clock -max $max_delay $ports
    set_input_delay -clock $clock -max $max_delay -clock_fall -add_delay $ports
    set setup [get_timing_paths -from $ports -delay_type max -max_paths 1]
    set hold [get_timing_paths -from $ports -delay_type min -max_paths 1]
    if {[llength $setup] != 1 || [llength $hold] != 1} {
        error "Missing DDR input timing paths"
    }
    puts $report "$half_window,[get_property SLACK $setup],[get_property SLACK $hold]"
    if {$half_window == 0.00} {
        foreach delay_type {min max} {
            report_timing -from $ports -delay_type $delay_type -max_paths 36 -nworst 2 \
                -file $out/ddr-nominal-$delay_type.rpt
        }
    }
}
close $report
report_timing -from $ports -delay_type min_max -max_paths 36 -file $out/ddr-paths.rpt
