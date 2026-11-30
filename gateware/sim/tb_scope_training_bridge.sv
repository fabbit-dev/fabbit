`timescale 1ns/1ps
`default_nettype none
module tb_scope_training_bridge;
  logic clk25 = 0, clk_word = 0;
  logic run_word = 1;
  always #20 clk25 = !clk25;
  always #5.333 if (run_word) clk_word = !clk_word;

  logic rst25 = 1, rst_word = 1, fault25 = 0, request = 0;
  logic [1:0] phase = 0;
  logic [7:0] frame_bits = 8'h0f;
  logic [63:0] lane_bits = 0;
  wire verify_sync, verify_custom, sync_pattern_ok, sync_ok, training_complete;
  wire ready, done, failed, reset_alignment, trained25;

  scope_training_bridge #(.TimeoutTicks(16), .DrainWords(8)) dut (.*);
  scope_frame_align align (
      .externally_trained(1'b0),
      .clk_word(clk_word), .rst(reset_alignment), .frame_bits(frame_bits),
      .lane_bits(lane_bits), .verify_sync(verify_sync), .verify_custom(verify_custom),
      .capture_enabled(1'b0), .frame_progress(), .sync_pattern_ok(sync_pattern_ok),
      .sync_ok(sync_ok), .frame_valid(), .frame_data()
  );

  task automatic issue(input logic [1:0] code);
    @(negedge clk25);
    if (!ready) $fatal(1, "bridge not ready");
    phase = code;
    request = 1;
    @(negedge clk25);
    request = 0;
  endtask

  task automatic reset_after_ack(input bit reset_controller, input bit second_phase);
    reset_word();
    @(negedge clk_word);
    lane_bits = {8{8'h0b}};
    issue(0);
    if (second_phase) begin
      wait (done);
      @(negedge clk_word);
      lane_bits = {8{8'hf4}};
      issue(1);
    end
    wait (dut.waiting && !dut.busy);
    @(negedge clk25);
    if (reset_controller)
      rst25 = 1;
    else
      rst_word = 1;
    request = 1;
    repeat (3) @(negedge clk25);
    rst25 = 0;
    rst_word = 0;
    repeat (8) begin
      @(negedge clk25);
      if (done || ready || verify_sync || verify_custom)
        $fatal(1, "old acknowledgment or held request escaped reset");
    end
    request = 0;
    wait (ready);
    if (done || training_complete) $fatal(1, "reset advanced training");
  endtask

  task automatic reset_word;
    @(negedge clk_word);
    rst_word = 1;
    repeat (2) @(negedge clk_word);
    rst_word = 0;
    wait (ready);
  endtask

  initial begin
    repeat (4) @(negedge clk25);
    rst25 = 0;
    rst_word = 0;
    wait (ready);
    issue(0);
    wait (verify_sync);
    repeat (5) @(negedge clk25);
    if (done || ready || training_complete) $fatal(1, "transport mistaken for sync");
    @(negedge clk_word);
    lane_bits = {8{8'h0b}};
    wait (done);

    issue(1);
    wait (verify_custom);
    repeat (4) @(negedge clk25);
    if (done || ready || training_complete) $fatal(1, "old pattern acknowledged as custom");
    @(negedge clk_word);
    lane_bits = {8{8'hf4}};
    wait (done);
    issue(2);
    @(negedge clk_word);
    lane_bits = 64'h0123456789abcdef;
    wait (!verify_custom);
    repeat (6) begin
      @(negedge clk_word);
      if (training_complete) $fatal(1, "normal drain skipped");
    end
    wait (done);
    if (!training_complete || failed) $fatal(1, "training failed");

    // Three transfers leave both mailbox toggles high. Reset only K4.
    @(negedge clk25);
    rst25 = 1;
    @(negedge clk25);
    rst25 = 0;
    wait (ready);
    repeat (6) @(negedge clk25);
    if (done || verify_sync || verify_custom || sync_ok || training_complete)
      $fatal(1, "completed transaction survived reset");

    reset_word();
    issue(1);
    wait (failed);
    if (done || training_complete) $fatal(1, "out-of-order command accepted");
    reset_word();
    issue(0);
    wait (verify_sync);
    @(negedge clk_word);
    run_word = 0;
    wait (failed);
    if (done || training_complete) $fatal(1, "clock stop did not abort");
    run_word = 1;
    @(negedge clk_word);
    lane_bits = {8{8'h0b}};
    repeat (8) @(negedge clk25);
    if (done || ready || training_complete) $fatal(1, "late acknowledgment escaped timeout");
    reset_word();
    issue(0);
    wait (verify_sync);
    @(negedge clk25);
    rst25 = 1;
    @(negedge clk25);
    rst25 = 0;
    wait (ready);
    if (done || verify_sync || training_complete) $fatal(1, "old transaction survived reset");
    for (int test_case = 0; test_case < 4; test_case++)
      reset_after_ack(test_case[0], test_case[1]);
    @(negedge clk_word);
    lane_bits = {8{8'h0b}};
    issue(0);
    wait (dut.waiting && !dut.busy);
    @(negedge clk25);
    fault25 = 1;
    @(negedge clk25);
    if (!failed || done) $fatal(1, "fault lost to coincident acknowledgment");
    $display("PASS Scope training bridge: fresh patterns, ordered phases, drain, timeout and reset");
    $finish;
  end
  initial begin
    #15000;
    $fatal(1, "simulation timed out");
  end
endmodule
