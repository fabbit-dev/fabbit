`timescale 1ns/1ps
`default_nettype none

module tb_scope_capture;
  logic clk_word = 0, clk25 = 0;
  always #5.333 clk_word = !clk_word;
  always #20 clk25 = !clk25;

  logic rst_word = 1, rst25 = 1, rearm25 = 0, fault25 = 0;
  logic training_request = 0, capture_enabled = 0;
  logic [1:0] training_phase = 0;
  wire training_ready, training_done, training_failed;
  logic [7:0] frame_bits = 8'h0f;
  logic [63:0] lane_bits = 0;
  logic begin_capture = 0, start_epoch = 0, release_record = 0, read_word = 0;
  logic [31:0] capture_epoch = 0, capture_sequence = 0, new_epoch = 0;
  logic [2:0] read_address = 0;
  wire sync_pattern_ok, sync_ok, capture_busy, rearm_ready25, permit25;
  wire epoch_accepted, record_available, read_valid;
  wire [63:0] read_data;

  wire externally_trained25 = 1'b0;
  wire buffer_reset_request = 1'b0;
  wire frame_progress, loss_after_permit;
  wire [63:0] aligned_frame;
  scope_capture #(.Depth(8)) dut (.*);
  logic unexpected_epoch = 0;

  task automatic phase(input logic [1:0] mode);
    wait (training_ready);
    @(negedge clk25);
    training_phase = mode;
    training_request = 1;
    @(negedge clk25);
    training_request = 0;
    wait (training_done);
  endtask

  task automatic qualify(input logic [31:0] epoch);
    @(negedge clk_word);
    rst_word = 1;
    capture_enabled = 0;
    @(negedge clk_word);
    rst_word = 0;
    frame_bits = 8'h0f;
    capture_enabled = 1;
    repeat (12) @(negedge clk25);
    rearm25 = 1;
    @(negedge clk25);
    if (permit25 || !capture_busy)
      $fatal(1, "early capture enable escaped training interlock");
    @(negedge clk_word);
    lane_bits = {8{8'h0b}};
    phase(0);
    if (sync_pattern_ok || sync_ok) $fatal(1, "completed sync phase remained active");
    @(negedge clk_word);
    lane_bits = {8{8'hf4}};
    repeat (11) @(negedge clk_word);
    phase(1);
    if (!sync_ok || permit25 || !capture_busy) $fatal(1, "custom phase did not stay gated");
    @(negedge clk_word);
    lane_bits = 0;
    repeat (13) @(negedge clk_word);
    phase(2);
    if (training_failed) $fatal(1, "training failed");
    repeat (4) @(negedge clk25);
    if (permit25 || !capture_busy)
      $fatal(1, "held rearm qualified after training");
    rearm25 = 0;
    @(negedge clk25);
    rearm25 = 1;
    @(negedge clk25);
    rearm25 = 0;
    if (unexpected_epoch && epoch_accepted)
      $fatal(1, "held epoch request accepted after permit recovered");
    start_epoch = 0;
    @(negedge clk25);
    new_epoch = epoch;
    start_epoch = 1;
    #1;
    if (!permit25 || !epoch_accepted) $fatal(1, "epoch rejected");
    @(negedge clk25);
    start_epoch = 0;
    capture_epoch = epoch;
    wait (!capture_busy);
  endtask

  task automatic start(input logic [31:0] sequence_number);
    @(negedge clk_word);
    capture_sequence = sequence_number;
    begin_capture = 1;
  endtask

  initial begin
    repeat (4) @(negedge clk25);
    rst25 = 0;
    qualify(7);
    start(1);
    repeat (3) @(negedge clk_word);
    frame_bits = 8'h00;
    @(negedge clk_word);
    frame_bits = 8'h0f;
    repeat (24) @(negedge clk25);
    if (record_available || permit25) $fatal(1, "interrupted capture escaped");
    new_epoch = 8;
    start_epoch = 1;
    unexpected_epoch = 1;
    qualify(8);
    unexpected_epoch = 0;
    repeat (24) @(negedge clk25);
    if (capture_busy || record_available) $fatal(1, "held request restarted after reset");

    @(negedge clk_word);
    begin_capture = 0;
    start(1);
    for (int i = 0; i < 8; i++) begin
      lane_bits = 64'h0123_4567_89ab_cde0 + 64'(i);
      @(negedge clk_word);
    end
    wait (record_available);
    for (int i = 0; i < 8; i++) begin
      @(negedge clk25);
      read_word = 1;
      read_address = i[2:0];
      @(posedge clk25);
      #1;
      if (!read_valid || read_data !== 64'h0123_4567_89ab_cde0 + 64'(i))
        $fatal(1, "word %0d corrupt", i);
    end
    @(negedge clk25);
    read_word = 0;
    release_record = 1;
    @(negedge clk25);
    release_record = 0;
    repeat (24) @(negedge clk25);
    if (capture_busy || record_available) $fatal(1, "held request recaptured after release");

    @(negedge clk_word);
    begin_capture = 0;
    start(2);
    @(negedge clk_word);
    begin_capture = 0;
    repeat (12) @(negedge clk_word);
    @(negedge clk25);
    fault25 = 1;
    repeat (24) @(negedge clk25);
    if (record_available || read_valid || permit25) $fatal(1, "quarantined record escaped");
    $display("PASS Scope capture path: alignment, 8 words, held requests and fault rejection");
    $finish;
  end
  initial begin
    #20000;
    $fatal(1, "simulation timed out");
  end
endmodule
