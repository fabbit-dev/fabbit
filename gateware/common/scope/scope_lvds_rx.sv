`default_nettype none

// HMCAD1511 dual mode, 375 MHz DDR. FCLK is sampled as the ninth
// data lane. The downstream aligner locates D0 using the FCLK word.
module scope_lvds_rx (
    input wire lclk_p, lclk_n,
    input wire fclk_p, fclk_n,
    input wire [7:0] data_p, data_n,
    input wire reset,
    output wire clk_word, rst_word,
    output wire [7:0] frame_bits,
    output wire [63:0] lane_bits
);
  wire lclk, clk_io;
  wire [8:0] serial_p = {fclk_p, data_p};
  wire [8:0] serial_n = {fclk_n, data_n};
  wire [71:0] words;

  IBUFDS #(.IOSTANDARD("LVDS_25"), .DIFF_TERM("FALSE")) clock_input (
      .I(lclk_p), .IB(lclk_n), .O(lclk)
  );
  BUFIO io_clock (.I(lclk), .O(clk_io));
  BUFR #(.BUFR_DIVIDE("4"), .SIM_DEVICE("7SERIES")) word_clock (
      .I(lclk), .CE(1'b1), .CLR(1'b0), .O(clk_word)
  );
  reset_sync word_reset (.clk(clk_word), .rst_in(reset), .rst_out(rst_word));

  for (genvar lane = 0; lane < 9; lane++) begin : g_lane
    wire serial_data;
    wire [7:0] word_bits;
    IBUFDS #(.IOSTANDARD("LVDS_25"), .DIFF_TERM("FALSE")) data_input (
        .I(serial_p[lane]), .IB(serial_n[lane]), .O(serial_data)
    );
    ISERDESE2 #(.DATA_RATE("DDR"), .DATA_WIDTH(8), .INTERFACE_TYPE("NETWORKING"),
                .IOBDELAY("NONE"), .NUM_CE(1), .SERDES_MODE("MASTER")) deserializer (
        .CLK(clk_io), .CLKB(~clk_io), .CLKDIV(clk_word), .CLKDIVP(1'b0),
        .D(serial_data), .DDLY(1'b0), .RST(rst_word), .BITSLIP(1'b0),
        .CE1(1'b1), .CE2(1'b1), .DYNCLKDIVSEL(1'b0), .DYNCLKSEL(1'b0),
        .OCLK(1'b0), .OCLKB(1'b0), .OFB(1'b0), .SHIFTIN1(1'b0), .SHIFTIN2(1'b0),
        .SHIFTOUT1(), .SHIFTOUT2(), .O(),
        .Q1(word_bits[7]), .Q2(word_bits[6]), .Q3(word_bits[5]), .Q4(word_bits[4]),
        .Q5(word_bits[3]), .Q6(word_bits[2]), .Q7(word_bits[1]), .Q8(word_bits[0])
    );
    assign words[lane*8 +: 8] = word_bits;
  end

  assign lane_bits = words[63:0];
  assign frame_bits = words[71:64];
endmodule
