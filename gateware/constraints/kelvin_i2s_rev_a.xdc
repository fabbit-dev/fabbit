# Optional Rev. A fragment. The integrating top must expose these exact ports.
# Mainboard native J1001 pins 173/177/179, module FPGA bank 14 at 3.3 V.
set_property -dict {PACKAGE_PIN U21 IOSTANDARD LVCMOS33 DRIVE 4 SLEW SLOW} [get_ports kelvin_i2s_bclk]
set_property -dict {PACKAGE_PIN T20 IOSTANDARD LVCMOS33 DRIVE 4 SLEW SLOW} [get_ports kelvin_i2s_lrclk]
set_property -dict {PACKAGE_PIN P19 IOSTANDARD LVCMOS33 DRIVE 4 SLEW SLOW} [get_ports kelvin_i2s_din]
