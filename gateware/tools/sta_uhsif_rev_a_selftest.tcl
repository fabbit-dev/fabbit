# Run from repository root. Compile and route the FPGA only, with no bitstream.
proc report_uhsif_paths {out} {
    set data [get_ports {data[*]}]
    set control [get_ports {cs_n wr_n rd_n oe_n eop_n sel[*]}]
    set flags [get_ports {rdne wrnf}]
    set registers [all_registers -clock [get_clocks uhsif_pclk]]
    set data_iobufs [get_cells -hier -filter {REF_NAME == IOBUF}]
    if {[llength $data_iobufs] != 16} { error "Expected 16 bidirectional DATA IOBUFs" }
    set payload_pins [get_pins -of_objects $data_iobufs -filter {REF_PIN_NAME == I}]
    set drive_pins [get_pins -of_objects $data_iobufs -filter {REF_PIN_NAME == T}]
    if {[llength $payload_pins] != 16 || [llength $drive_pins] != 16} { error "DATA IOBUF paths missing" }
    foreach delay {min max} {
        report_timing -from $registers -to $registers -delay_type $delay -max_paths 16 -file $out/internal-$delay.rpt
        report_timing -from $data -delay_type $delay -max_paths 16 -file $out/data-input-$delay.rpt
        report_timing -from $control -to $registers -delay_type $delay -max_paths 16 -file $out/control-input-$delay.rpt
        report_timing -from [get_clocks uhsif_pclk] -through $payload_pins -to $data -delay_type $delay -max_paths 16 -file $out/data-output-$delay.rpt
        report_timing -from $registers -through $drive_pins -to $data -delay_type $delay -max_paths 16 -file $out/data-drive-$delay.rpt
        report_timing -from [get_clocks uhsif_pclk] -to $flags -delay_type $delay -max_paths 8 -file $out/flag-output-$delay.rpt
        report_timing -from $control -through $drive_pins -to $data -delay_type $delay -max_paths 16 -file $out/turnaround-control-to-pad-$delay.rpt
        # At IOBUF T, falling enables the driver and rising releases DATA.
        report_timing -from $control -fall_through $drive_pins -to $data -delay_type $delay -max_paths 16 -file $out/turnaround-control-enable-$delay.rpt
        report_timing -from $control -rise_through $drive_pins -to $data -delay_type $delay -max_paths 16 -file $out/turnaround-control-release-$delay.rpt
        report_timing -from $registers -fall_through $drive_pins -to $data -delay_type $delay -max_paths 16 -file $out/turnaround-window-enable-$delay.rpt
        report_timing -from $registers -rise_through $drive_pins -to $data -delay_type $delay -max_paths 16 -file $out/turnaround-window-release-$delay.rpt
    }
}

set out [lindex $argv 0]
if {$out eq ""} { set out build/vivado/uhsif-rev-a-selftest }
file mkdir $out
if {[lindex $argv 1] eq "reanalyze_66"} {
    open_checkpoint $out/routed.dcp
    create_clock -name uhsif_pclk -period 15.000 -waveform {0 7.500} [get_ports pclk]
    set inputs [get_ports {data[*] cs_n wr_n rd_n oe_n eop_n sel[*]}]
    set outputs [get_ports {data[*] rdne wrnf}]
    foreach mode {min max} {
        set_input_delay -clock uhsif_pclk -$mode 0 $inputs
        set_output_delay -clock uhsif_pclk -$mode 0 $outputs
    }
    report_timing_summary -report_unconstrained -file $out/timing-summary-66MHz.rpt
    file mkdir $out/66MHz
    report_uhsif_paths $out/66MHz
    set setup_slack [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
    set hold_slack [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
    if {$setup_slack < 0 || $hold_slack < 0} {
        error "FPGA diagnostic timing also fails at 66 2/3 MHz; reports preserved"
    }
    return
}
exec python3 hardware/models/digital/uhsif_profile_xdc.py
read_verilog -sv {gateware/common/uhsif_fpga_slave.sv gateware/diag/uhsif_rev_a_selftest.sv}
read_xdc gateware/constraints/uhsif_rev_a_selftest.xdc
synth_design -top uhsif_rev_a_selftest -part xc7a50tfgg484-1
report_utilization -file $out/synth-utilization.rpt
opt_design
place_design
route_design
report_timing_summary -report_unconstrained -file $out/timing-summary.rpt
report_clock_utilization -file $out/clock-utilization.rpt
report_clock_networks -file $out/clock-networks.rpt
set regional [get_cells -hier -filter {REF_NAME == BUFR}]
set global [get_cells -hier -filter {REF_NAME == BUFG || REF_NAME == BUFGCTRL}]
if {[llength $regional] != 1 || [llength $global] != 0} {
    error "Expected one routed regional UHSIF clock and no global clock buffer"
}
report_io -file $out/io.rpt
report_route_status -file $out/route-status.rpt
report_drc -file $out/drc.rpt
report_exceptions -file $out/exceptions.rpt
report_uhsif_paths $out
write_checkpoint -force $out/routed.dcp
set setup_slack [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set hold_slack [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
set status [open $out/fpga-profile-wns.txt w]
puts $status "setup_slack_ns=$setup_slack
hold_slack_ns=$hold_slack"
close $status
if {$setup_slack < 0 || $hold_slack < 0} {
    error "FPGA diagnostic timing fails at 80 MHz with this FPGA-only delay model; reports preserved"
}
