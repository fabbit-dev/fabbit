`timescale 1ns/1ps
`default_nettype none
module tb_scope_lvds_rx;
  logic lclk_p = 0, reset = 1;
  wire lclk_n = ~lclk_p;
  logic fclk_p = 0;
  wire fclk_n = ~fclk_p;
  logic [7:0] data_p = 0;
  wire [7:0] data_n = ~data_p;
  wire clk_word, rst_word;
  wire [7:0] frame_bits;
  wire [63:0] lane_bits;
  wire sync_pattern_ok, sync_ok, frame_valid;
  wire [63:0] frame_data;
  logic verify_sync = 0, verify_custom = 0, capture_enabled = 0;
  logic [2:0] bit_index = 0;
  logic [63:0] pattern = 0;
  logic suppress_fclk = 0;
  localparam logic [63:0] Samples = 64'h19a0_4ef7_38c1_b502;

  scope_lvds_rx receiver (.*);
  scope_frame_align align (
      .externally_trained(1'b0),
      .clk_word(clk_word), .rst(rst_word), .frame_bits(frame_bits), .lane_bits(lane_bits),
      .verify_sync(verify_sync), .verify_custom(verify_custom), .capture_enabled(capture_enabled),
      .frame_progress(), .sync_pattern_ok(sync_pattern_ok), .sync_ok(sync_ok),
      .frame_valid(frame_valid), .frame_data(frame_data)
  );

  always #1.333 lclk_p = !lclk_p;
  always @(lclk_p) begin
    #0.666;
    fclk_p = !suppress_fclk && bit_index < 4;
    for (int lane = 0; lane < 8; lane++)
      data_p[lane] = pattern[lane*8 + int'(bit_index)];
    bit_index = bit_index + 1'b1;
  end

  initial begin
    #150 reset = 0;
    wait (!rst_word);
    @(negedge clk_word);
    pattern = {8{8'h0b}};
    repeat (8) @(negedge clk_word);
    verify_sync = 1;
    repeat (12) @(negedge clk_word);
    if (!sync_pattern_ok) $fatal(1, "serial sync failed");
    verify_sync = 0;
    pattern = {8{8'hf4}};
    repeat (8) @(negedge clk_word);
    verify_custom = 1;
    repeat (12) @(negedge clk_word);
    if (!sync_ok) $fatal(1, "serial custom training failed");
    verify_custom = 0;
    pattern = Samples;
    repeat (8) @(negedge clk_word);
    capture_enabled = 1;
    repeat (8) begin
      @(negedge clk_word);
      if (!frame_valid || frame_data !== Samples)
        $fatal(1, "serial lane order or bits differ: %h", frame_data);
    end
    suppress_fclk = 1;
    repeat (8) @(negedge clk_word);
    if (frame_valid) $fatal(1, "loss of serial FCLK ignored");
    $display("PASS Scope LVDS SecureIP: eight data lanes, FCLK training and loss");
    $finish;
  end
  initial begin
    #10000;
    $fatal(1, "simulation timed out");
  end
endmodule
