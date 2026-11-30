# Rev. A audio profile. UHSIF pads are used exclusively by a CH32 GPIO master.
set_property -dict {PACKAGE_PIN K4 IOSTANDARD LVCMOS33} [get_ports clk]
set_property -dict {PACKAGE_PIN N13 IOSTANDARD LVCMOS33} [get_ports {data[0]}]
set_property -dict {PACKAGE_PIN N14 IOSTANDARD LVCMOS33} [get_ports {data[1]}]
set_property -dict {PACKAGE_PIN P15 IOSTANDARD LVCMOS33} [get_ports {data[2]}]
set_property -dict {PACKAGE_PIN P16 IOSTANDARD LVCMOS33} [get_ports {data[3]}]
set_property -dict {PACKAGE_PIN R16 IOSTANDARD LVCMOS33} [get_ports {data[4]}]
set_property -dict {PACKAGE_PIN N17 IOSTANDARD LVCMOS33} [get_ports {data[5]}]
set_property -dict {PACKAGE_PIN V17 IOSTANDARD LVCMOS33} [get_ports {data[6]}]
set_property -dict {PACKAGE_PIN P17 IOSTANDARD LVCMOS33} [get_ports {data[7]}]
set_property -dict {PACKAGE_PIN U17 IOSTANDARD LVCMOS33} [get_ports {data[8]}]
set_property -dict {PACKAGE_PIN W17 IOSTANDARD LVCMOS33} [get_ports {data[9]}]
set_property -dict {PACKAGE_PIN T18 IOSTANDARD LVCMOS33} [get_ports {data[10]}]
set_property -dict {PACKAGE_PIN R17 IOSTANDARD LVCMOS33} [get_ports {data[11]}]
set_property -dict {PACKAGE_PIN AA18 IOSTANDARD LVCMOS33} [get_ports {data[12]}]
set_property -dict {PACKAGE_PIN U18 IOSTANDARD LVCMOS33} [get_ports {data[13]}]
set_property -dict {PACKAGE_PIN R18 IOSTANDARD LVCMOS33} [get_ports {data[14]}]
set_property -dict {PACKAGE_PIN AB18 IOSTANDARD LVCMOS33} [get_ports {data[15]}]
set_property -dict {PACKAGE_PIN Y18 IOSTANDARD LVCMOS33} [get_ports {pclk}]
set_property -dict {PACKAGE_PIN U20 IOSTANDARD LVCMOS33} [get_ports {cs_n}]
set_property -dict {PACKAGE_PIN W19 IOSTANDARD LVCMOS33} [get_ports {wr_n}]
set_property -dict {PACKAGE_PIN AB21 IOSTANDARD LVCMOS33} [get_ports {rd_n}]
set_property -dict {PACKAGE_PIN Y21 IOSTANDARD LVCMOS33} [get_ports {oe_n}]
set_property -dict {PACKAGE_PIN AA19 IOSTANDARD LVCMOS33} [get_ports {eop_n}]
set_property -dict {PACKAGE_PIN Y19 IOSTANDARD LVCMOS33} [get_ports {sel[0]}]
set_property -dict {PACKAGE_PIN R19 IOSTANDARD LVCMOS33} [get_ports {sel[1]}]
set_property -dict {PACKAGE_PIN N15 IOSTANDARD LVCMOS33} [get_ports {wrnf}]
set_property -dict {PACKAGE_PIN AB20 IOSTANDARD LVCMOS33} [get_ports {rdne}]
set_property -dict {PACKAGE_PIN K19 IOSTANDARD LVCMOS33 DRIVE 4 SLEW SLOW} [get_ports fpga_ready]

# Model the GPIO master's 1 us input setup/hold and flag response aperture
# around a 2 us period, allowing 100 ns for board and control skew. Steady
# PCLK is unnecessary. The actual GPIO transfer can pause between pulses.
create_clock -name kelvin_gpio_pclk -period 2000.000 [get_ports pclk]
set audio_bus_inputs [get_ports {data[*] cs_n wr_n rd_n oe_n eop_n sel[*]}]
set_input_delay -clock kelvin_gpio_pclk -max 1100.0 $audio_bus_inputs
set_input_delay -clock kelvin_gpio_pclk -min 900.0 $audio_bus_inputs
set_output_delay -clock kelvin_gpio_pclk -max 1100.0 [get_ports wrnf]
set_output_delay -clock kelvin_gpio_pclk -min 900.0 [get_ports wrnf]
set_property -dict {DRIVE 4 SLEW SLOW} [get_ports {rdne wrnf}]
set_property BITSTREAM.CONFIG.UNUSEDPIN PULLNONE [current_design]

# Restrict exceptions to the four synchronizer entry pins.
set_false_path -to [get_pins {
    sound/closed_request_cdc/s_reg[0]/D sound/mute_request_cdc/s_reg[0]/D
    sound/closed_ack_cdc/s_reg[0]/D sound/mute_ack_cdc/s_reg[0]/D
}]

# DIN and LRCLK update two audio cycles away from every BCLK sampling edge.
# Bound each output path to 40 ns from its launching clock so asymmetry at
# the FPGA pins remains well within the MAX98357A 10 ns setup/hold budget.
set_max_delay 40.0 -from [get_clocks -of_objects [get_pins audio_mmcm/CLKOUT0]]     -to [get_ports {kelvin_i2s_bclk kelvin_i2s_lrclk kelvin_i2s_din}]
set_max_delay 40.0 -from [get_clocks -of_objects [get_pins audio_mmcm/CLKOUT0]] -to [get_ports fpga_ready]
