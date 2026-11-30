# Run from gateware/ with Vivado in batch mode.
set root [pwd]
set out [file normalize [lindex $argv 0]]
file mkdir $out
cd $out
set top tb_scope_lvds_rx
set expected {PASS Scope LVDS SecureIP}
set sources [list [file join $root common/cdc/reset_sync.sv]]
if {[lindex $argv 1] eq "capture"} {
    set top tb_scope_lvds_capture
    set expected {PASS Scope LVDS capture}
    lappend sources [file join $root common/cdc/sync_bit.sv] \
        [file join $root common/mem/ram_sdp.sv] [file join $root profiles/retro/retro_mailbox.sv]
    lappend sources {*}[lsort [glob [file join $root common/scope/*.sv]]]
} else {
    lappend sources [file join $root common/scope/scope_lvds_rx.sv] \
        [file join $root common/scope/scope_frame_align.sv]
}
lappend sources [file join $root sim/$top.sv]
exec xvlog --sv {*}$sources > compile.log 2>@1
exec xvlog [file join $env(XILINX_VIVADO) data verilog src glbl.v] >> compile.log 2>@1
exec xelab work.$top work.glbl -L unisims_ver -L secureip -s scope_lvds_test > elaborate.log 2>@1
exec xsim scope_lvds_test -runall > sim.log 2>@1
set log [open sim.log r]
set result [read $log]
close $log
puts $result
if {[string match {*Fatal:*} $result] || [string first $expected $result] < 0} {
    error "Scope LVDS simulation failed"
}
