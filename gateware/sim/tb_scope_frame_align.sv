`timescale 1ns/1ps
`default_nettype none

module tb_scope_frame_align;
  logic clk_word = 0;
  always #5 clk_word = !clk_word;
  logic rst = 1, verify_sync = 0, verify_custom = 0, capture_enabled = 0;
  logic [7:0] frame_bits = 0;
  logic [63:0] lane_bits = 0;
  wire frame_progress, sync_pattern_ok, sync_ok, frame_valid;
  wire [63:0] frame_data;

  wire externally_trained = 1'b0;
  scope_frame_align dut (.*);

  function automatic [7:0] word_at(input [7:0] left, right, input int offset);
    logic [15:0] adjacent;
    adjacent = {right, left};
    return adjacent[8-offset +: 8];
  endfunction

  task automatic drive(
      input int offset, input [63:0] left, right, input [7:0] marker
  );
    @(negedge clk_word);
    frame_bits = word_at(marker, marker, offset);
    for (int lane = 0; lane < 8; lane++)
      lane_bits[lane*8 +: 8] = word_at(left[lane*8 +: 8], right[lane*8 +: 8], offset);
    #1;
  endtask

  localparam logic [63:0] Pattern = {8{8'h0b}};
  localparam logic [63:0] Custom = {8{8'hf4}};
  localparam logic [63:0] ReversedInvertedCustom = {8{8'hd0}};
  localparam logic [63:0] FrameA = 64'h190e_fe70_a631_c248;
  localparam logic [63:0] FrameB = 64'hc190_53d8_f732_68ba;
  initial begin
    repeat (2) @(posedge clk_word);
    #1 rst = 0;
    verify_custom = 1;
    repeat (7) drive(0, Custom, Custom, 8'h0f);
    if (sync_ok || frame_valid) $fatal(1, "custom alone qualified");
    verify_custom = 0;
    for (int phase = 0; phase < 8; phase++) begin
      rst = 1;
      capture_enabled = 0;
      verify_sync = 1;
      repeat (2) @(posedge clk_word);
      #1 rst = 0;
      for (int lane = 0; lane < 8; lane++) begin
        logic [63:0] wrong;
        wrong = Pattern ^ (64'h1 << (lane*8));
        repeat (7) drive(phase, wrong, wrong, 8'h0f);
        if (sync_pattern_ok || sync_ok || frame_valid) $fatal(1, "bad sync lane %0d, phase %0d", lane, phase);
      end
      repeat (7) drive(phase, Pattern, Pattern, 8'h0f);
      if (sync_ok || frame_valid) $fatal(1, "sync alone qualified, phase %0d", phase);
      verify_sync = 0;
      verify_custom = 1;
      repeat (7) drive(phase, Pattern, Pattern, 8'h0f);
      if (sync_ok || frame_valid) $fatal(1, "old pattern qualified in second phase");
      repeat (7) drive(phase, ReversedInvertedCustom, ReversedInvertedCustom, 8'h0f);
      if (sync_ok || frame_valid) $fatal(1, "reversed-inverted bits qualified");
      repeat (7) drive(phase, Custom, Custom, 8'h0f);
      if (!sync_ok || frame_valid) $fatal(1, "custom failed or escaped");
      verify_custom = 0;
      drive(phase, Custom, FrameA, 8'h0f);
      if (frame_valid) $fatal(1, "discard interval failed");
      capture_enabled = 1;
      drive(phase, FrameA, FrameB, 8'h0f);
      if (!frame_valid || frame_data !== FrameA) $fatal(1, "frame A, phase %0d", phase);
      drive(phase, FrameB, FrameA, 8'h0f);
      if (!frame_valid || frame_data !== FrameB) $fatal(1, "frame B, phase %0d", phase);
      drive((phase + 1) % 8, FrameA, FrameB, 8'h0f);
      if (sync_ok || frame_valid) $fatal(1, "changed phase retained lock");
      repeat (7) drive(phase, FrameA, FrameB, 8'h0f);
      if (sync_ok || frame_valid) $fatal(1, "normal data retrained sync");
      verify_sync = 1;
      repeat (7) drive(phase, Pattern, Pattern, 8'h0f);
      verify_sync = 0;
      verify_custom = 1;
      repeat (7) drive(phase, Custom, Custom, 8'h0f);
      if (!sync_ok) $fatal(1, "retraining failed");
      drive(phase, Pattern, Pattern, 8'hff);
      if (sync_ok || frame_valid) $fatal(1, "stuck FCLK retained lock");
      verify_custom = 0;
    end
    $display("PASS Scope frame align: 8 phases, 64 lane faults, frame order and lock loss");
    $finish;
  end
  initial begin
    #100000;
    $fatal(1, "simulation timed out");
  end
endmodule
