`timescale 1ns/1ps
`default_nettype none

module tb_scope_receiver_guard;
  logic clk_word = 0, clk25 = 0;
  logic run_word = 1;
  always #5.333 if (run_word) clk_word = !clk_word;
  always #20 clk25 = !clk25;
  logic rst_word = 1, rst25 = 1;
  logic verify_sync = 0, verify_custom = 0, capture_enabled = 0;
  logic rearm25 = 0, fault25 = 0;
  logic [7:0] frame_bits = 8'h0f;
  logic [63:0] lane_bits = 0;
  wire sync_pattern_ok, sync_ok, frame_valid, rearm_ready25, permit25;
  wire [63:0] frame_data;

  wire externally_trained = 1'b0;
  wire frame_progress;
  scope_receiver_guard dut (.*);

  task automatic arm;
    @(negedge clk25);
    rearm25 = 1;
    @(negedge clk25);
    rearm25 = 0;
  endtask

  task automatic train;
    @(negedge clk_word);
    rst_word = 1;
    capture_enabled = 0;
    @(negedge clk_word);
    rst_word = 0;
    frame_bits = 8'h0f;
    lane_bits = {8{8'h0b}};
    verify_sync = 1;
    repeat (8) @(negedge clk_word);
    verify_sync = 0;
    verify_custom = 1;
    lane_bits = {8{8'hf4}};
    repeat (8) @(negedge clk_word);
    if (!sync_ok) $fatal(1, "training failed");
    verify_custom = 0;
    lane_bits = 64'h0123456789abcdef;
    repeat (4) @(negedge clk_word);
    capture_enabled = 1;
    repeat (12) @(negedge clk25);
    if (!frame_valid || frame_data !== 64'h0123456789abcdef)
      $fatal(1, "local data unavailable");
    if (permit25) $fatal(1, "permit asserted without rearm");
    arm();
    if (!permit25) $fatal(1, "trained receiver failed to arm");
  endtask

  initial begin
    repeat (3) @(negedge clk25);
    rst25 = 0;
    arm();
    if (permit25) $fatal(1, "untrained receiver armed");
    for (int phase = 0; phase < 8; phase++) begin
      train();
      repeat (phase + 1) @(negedge clk_word);
      frame_bits = 8'h00;
      #1;
      if (frame_valid) $fatal(1, "bad frame accepted locally");
      @(negedge clk_word);
      frame_bits = 8'h0f;
      repeat (4) @(negedge clk25);
      if (permit25 || frame_valid) $fatal(1, "one-word failure missed");
      arm();
      if (permit25) $fatal(1, "stale training allowed rearm");
    end
    train();
    @(negedge clk_word);
    run_word = 0;
    repeat (10) @(negedge clk25);
    if (permit25) $fatal(1, "stopped word clock missed");
    run_word = 1;
    repeat (12) @(negedge clk25);
    if (permit25) $fatal(1, "restart cleared watchdog failure");
    train();
    @(negedge clk25);
    fault25 = 1;
    rearm25 = 1;
    #1;
    if (permit25) $fatal(1, "fault did not override rearm");
    @(negedge clk25);
    fault25 = 0;
    rearm25 = 0;
    #1;
    if (permit25) $fatal(1, "fault was not latched");
    $display("PASS Scope receiver guard: 8 one-word faults, stopped word clock and rearm priority");
    $finish;
  end
  initial begin
    #30000;
    $fatal(1, "simulation timed out");
  end
endmodule
