# Run from gateware/. This isolated receiver build does not produce a bitstream.
set out [file normalize [lindex $argv 0]]
set harness [file normalize [lindex $argv 1]]
set root [file dirname [file dirname [file normalize [info script]]]]
file mkdir $out
cd $out
foreach file {common/cdc/sync_bit.sv common/cdc/reset_sync.sv common/mem/ram_sdp.sv profiles/retro/retro_mailbox.sv} {
    read_verilog -sv [file join $root $file]
}
read_verilog -sv [glob [file join $root common/scope/*.sv]]
read_xdc [file join $root constraints/scope_lvds.xdc]
read_verilog -sv $harness
synth_design -top scope_cdc_harness -part xc7a50tfgg484-1 -flatten_hierarchy none
set_property PACKAGE_PIN K4 [get_ports clk25]
set_property IOSTANDARD LVCMOS33 [get_ports clk25]
create_clock -name scope_control -period 40.000 [get_ports clk25]

set bundles {}
foreach {instance width} {
    capture/buffer/epoch_to_writer 32
    capture/buffer/lease 64
} {
    set from [get_pins -quiet -hierarchical -regexp         [format {^dut/%s/payload_reg\[[0-9]+\]/C$} $instance]]
    set to [get_pins -quiet -hierarchical -regexp         [format {^dut/%s/received_q_reg\[[0-9]+\]/D$} $instance]]
    if {[llength $from] != $width || [llength $to] != $width} {
        error "$instance expected $width launch and receive pins, got [llength $from]/[llength $to]"
    }
    set clocks [get_clocks -of_objects [get_pins -of_objects [get_cells -of_objects $to] -filter {REF_PIN_NAME == C}]]
    if {[llength $clocks] != 1} {error "Missing unique receiver clock for $instance"}
    set period [get_property PERIOD $clocks]
    set_max_delay -datapath_only $period -from $from -to $to
    set_bus_skew $period -from $from -to $to
    lappend bundles [list $instance $width $period $from $to]
}

# These control levels cross between the independent control and ADC clocks.
# Bound the route to the first synchronizer stage by its destination period.
foreach {source instance} {
    eye/custom_select25 eye/custom_cdc
    eye/normal_select25 eye/normal_cdc
    eye/measure_active25 eye/start_cdc
    eye/pass_word eye/pass_cdc
    eye/reject_word eye/reject_cdc
    capture/g_external\.trained_sync_source capture/g_external\.qualified_sync
} {
    set from [get_pins -quiet -hierarchical -regexp [format {^dut/%s_reg/C$} $source]]
    set to [get_pins -quiet -hierarchical -regexp [format {^dut/%s/s_reg\[0\]/D$} $instance]]
    if {[llength $from] != 1 || [llength $to] != 1} {error "Missing synchronizer path for $instance"}
    set clocks [get_clocks -of_objects [get_pins -of_objects [get_cells -of_objects $to] -filter {REF_PIN_NAME == C}]]
    if {[llength $clocks] != 1} {error "Missing unique receiver clock for $instance"}
    set_max_delay -datapath_only [get_property PERIOD $clocks] -from $from -to $to
}

opt_design
place_design
route_design
report_route_status -file $out/route.rpt
report_clock_utilization -file $out/clock-util.rpt
set lclk_net [get_nets -hier -filter {NAME =~ */input_stage/lclk_delayed}]
set clock_route [get_property ROUTE $lclk_net]
if {[llength $lclk_net] != 1 ||
    ![string match {*IDELAY*DATAOUT*IO_PLL_CLK*RCLK_BEFORE_DIV*} $clock_route]} {
    error "Expected calibrated LCLK to reach both dedicated clock buffers"
}
set fd [open $out/dedicated-lclk.txt w]
puts $fd $clock_route
close $fd
report_bus_skew -file $out/bus-skew.rpt
report_cdc -details -file $out/cdc.rpt
set summary [open $out/bundles.csv w]
puts $summary {mailbox,bits,limit_ns,worst_slack_ns}
foreach bundle $bundles {
    lassign $bundle instance width period from to
    set paths [get_timing_paths -from $from -to $to -delay_type max -max_paths $width]
    if {[llength $paths] != $width} {error "$instance timing coverage mismatch: [llength $paths]/$width"}
    set slack [lindex [lsort -real [get_property SLACK $paths]] 0]
    puts $summary "$instance,$width,$period,$slack"
    if {$slack < 0} {error "$instance violated payload bound"}
    report_timing -of_objects $paths -file $out/[string map {/ _} $instance].rpt
}
close $summary
write_checkpoint -force $out/routed.dcp
