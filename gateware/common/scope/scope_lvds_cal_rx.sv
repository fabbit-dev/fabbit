`default_nettype none

// Artix-7 clock and data receive path. clk25 is already globally buffered.
// The caller owns phase/BER policy and must hold export inhibited until trained.
module scope_lvds_cal_rx (
    input wire clk25, reset,
    input wire lclk_p, lclk_n,
    input wire fclk_p, fclk_n,
    input wire [7:0] data_p, data_n,
    input wire tap_request,
    input wire [4:0] tap_value,
    output wire calibrated25, tap_ready,
    output logic tap_applied,
    output wire [4:0] applied_value,
    output wire clk_word, rst_word, reset_request,
    output wire [7:0] frame_bits,
    output wire [63:0] lane_bits
);
  wire fb, fbg, ref200_raw, ref200, mmcm_locked;
  MMCME2_BASE #(.CLKIN1_PERIOD(40.0), .DIVCLK_DIVIDE(1), .CLKFBOUT_MULT_F(32.0),
                .CLKOUT0_DIVIDE_F(4.0)) delay_reference (
    .CLKIN1(clk25), .CLKFBIN(fbg), .CLKFBOUT(fb), .PWRDWN(1'b0),
    .RST(reset), .LOCKED(mmcm_locked), .CLKOUT0(ref200_raw)
  );
  BUFG ref_feedback (.I(fb), .O(fbg));
  BUFG ref_buf (.I(ref200_raw), .O(ref200));
  wire ref_reset, delay_rdy, phase_ctl_reset;
  logic cal_seen = 1'b0;
  logic cal_retry = 1'b0;
  // If RDY falls after successful calibration, reset the controller as UG471
  // requires before admitting a fresh tap. phase_ctl_reset stretches even a
  // short primitive fault into clk25 without a combinational reset loop.
  always_ff @(posedge clk25) begin
    cal_retry <= 1'b0;
    if (!phase_ctl_reset)
      cal_seen <= 1'b1;
    else if (cal_seen) begin
      cal_seen <= 1'b0;
      cal_retry <= 1'b1;
    end
  end

  // Artix-7 requires >=59.28 ns of reset with stable REFCLK (DS181).
  // At 200 MHz, 16 reference edges meet this even with arbitrary phase.

  reset_sync #(.Stages(16)) ref_rst (
    .clk(ref200), .rst_in(reset || !mmcm_locked || cal_retry), .rst_out(ref_reset)
  );
  (* IODELAY_GROUP = "scope_clock_cal" *)
  IDELAYCTRL controller (.REFCLK(ref200), .RST(ref_reset), .RDY(delay_rdy));
  wire primitive_fault = reset || !mmcm_locked || !delay_rdy;
  reset_sync ctl_rst (
    .clk(clk25), .rst_in(primitive_fault), .rst_out(phase_ctl_reset)
  );

  typedef enum logic [2:0] {NeedTap, PreHold, Load, PostHold, Armed, Fault} phase_t;
  phase_t phase = NeedTap;
  logic [3:0] guard_ticks = '0;
  logic [4:0] requested_value = '0;
  logic previous_request = 1'b1;
  wire request_edge = tap_request && !previous_request;
  assign calibrated25 = !phase_ctl_reset;
  assign tap_ready = calibrated25 && (phase == NeedTap || phase == Armed);

  always_ff @(posedge clk25) begin
    tap_applied <= 1'b0;
    previous_request <= tap_request;
    if (phase_ctl_reset) begin
      phase <= NeedTap;
      guard_ticks <= '0;
      previous_request <= 1'b1;
    end else if (tap_ready && request_edge) begin
      phase <= PreHold;
      requested_value <= tap_value;
      guard_ticks <= '0;
    end else begin
      case (phase)
        PreHold, PostHold: begin
          guard_ticks <= guard_ticks + 1'b1;
          if (&guard_ticks) begin
            if (phase == PreHold)
              phase <= Load;
            else if (applied_value == requested_value) begin
              phase <= Armed;
              tap_applied <= 1'b1;
            end else
              phase <= Fault;
          end
        end
        Load: phase <= PostHold;
        default: begin end
      endcase
    end
  end

  wire lclk, lclk_delayed, clk_io;
  IBUFDS #(.IOSTANDARD("LVDS_25"), .DIFF_TERM("FALSE")) lclk_input (
    .I(lclk_p), .IB(lclk_n), .O(lclk)
  );
  (* IODELAY_GROUP = "scope_clock_cal" *)
  IDELAYE2 #(.IDELAY_TYPE("VAR_LOAD"), .DELAY_SRC("IDATAIN"),
             .REFCLK_FREQUENCY(200.0), .HIGH_PERFORMANCE_MODE("TRUE"),
             .SIGNAL_PATTERN("CLOCK")) clock_delay (
    .IDATAIN(lclk), .DATAOUT(lclk_delayed), .C(clk25), .CE(1'b0),
    .INC(1'b0), .LD(phase == Load), .LDPIPEEN(1'b0), .REGRST(1'b0),
    .CINVCTRL(1'b0), .CNTVALUEIN(requested_value), .CNTVALUEOUT(applied_value),
    .DATAIN(1'b0)
  );
  BUFIO io_clock (.I(lclk_delayed), .O(clk_io));
  BUFR #(.BUFR_DIVIDE("4"), .SIM_DEVICE("7SERIES")) word_clock (
    .I(lclk_delayed), .CE(1'b1), .CLR(1'b0), .O(clk_word)
  );

  // Assert even if incoming LCLK is stopped. The reset request originates
  // in the control domain, before any word-domain reset synchronizer.
  logic hold_word = 1'b1;
  always_ff @(posedge clk25 or posedge primitive_fault)
    if (primitive_fault)
      hold_word <= 1'b1;
    else
      hold_word <= phase_ctl_reset || phase != Armed || (request_edge && tap_ready);
  assign reset_request = hold_word;

  reset_sync word_reset (
    .clk(clk_word), .rst_in(reset_request),
    .rst_out(rst_word)
  );

  wire [8:0] serial_p = {fclk_p, data_p};
  wire [8:0] serial_n = {fclk_n, data_n};
  wire [71:0] words;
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
