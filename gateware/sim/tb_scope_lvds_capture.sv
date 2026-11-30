`timescale 1ns/1ps
`default_nettype none

module tb_scope_lvds_capture;
  wire clk_word;
  logic clk25 = 0, lclk_p = 0, fclk_p = 0;
  logic run_lclk = 1;
  wire lclk_n = ~lclk_p, fclk_n = ~fclk_p;
  logic [7:0] data_p = 0;
  wire [7:0] data_n = ~data_p;
  logic [2:0] bit_index = 0;
  always #20 clk25 = !clk25;

  logic reset_adc_rx = 1, rst25 = 1, rearm25 = 0, fault25 = 0;
  logic training_request = 0, capture_enabled = 0;
  logic [1:0] training_phase = 0;
  wire training_ready, training_done, training_failed;
  logic suppress_frame = 0;
  logic [63:0] pattern = 0;
  localparam logic [63:0] Samples = 64'h19a0_4ef7_38c1_b502;
  logic begin_capture = 0, start_epoch = 0, release_record = 0, read_word = 0;
  logic [31:0] capture_epoch = 0, capture_sequence = 0, new_epoch = 0;
  logic [2:0] read_address = 0;
  wire sync_pattern_ok, sync_ok, capture_busy, rearm_ready25, permit25;
  wire epoch_accepted, record_available, read_valid;
  wire [63:0] read_data;

  always #1.333 if (run_lclk) lclk_p = !lclk_p;
  always @(lclk_p) begin
    // ADC phase 01, with one extra 375-MHz LCLK beat on FCLK and data.
    // Nonblocking delays preserve consecutive DDR events.
    fclk_p <= #4.000 (bit_index < 4 && !suppress_frame);
    for (int lane = 0; lane < 8; lane++)
      data_p[lane] <= #4.000 pattern[lane*8 + int'(bit_index)];
    bit_index = bit_index + 1'b1;
  end

  scope_lvds_capture #(.Depth(8)) dut (.*);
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
    reset_adc_rx = 1;
    capture_enabled = 0;
    @(negedge clk_word);
    reset_adc_rx = 0;
    suppress_frame = 0;
    capture_enabled = 1;
    repeat (12) @(negedge clk25);
    rearm25 = 1;
    @(negedge clk25);
    rearm25 = 0;
    if (rearm_ready25 || permit25 || !capture_busy)
      $fatal(1, "early capture enable escaped training interlock");
    @(negedge clk_word);
    pattern = {8{8'h0b}};
    phase(0);
    if (sync_pattern_ok || sync_ok) $fatal(1, "completed sync phase remained active");
    @(negedge clk_word);
    pattern = {8{8'hf4}};
    repeat (11) @(negedge clk_word);
    phase(1);
    if (sync_ok || permit25 || !capture_busy) $fatal(1, "custom phase did not stay gated");
    @(negedge clk_word);
    pattern = 0;
    repeat (13) @(negedge clk_word);
    phase(2);
    if (training_failed) $fatal(1, "training failed");
    wait (rearm_ready25);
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
    suppress_frame = 1;
    repeat (5) @(negedge clk_word);
    suppress_frame = 0;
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
    pattern = Samples;
    repeat (12) @(negedge clk_word);
    start(1);
    wait (record_available);
    for (int i = 0; i < 8; i++) begin
      @(negedge clk25);
      read_word = 1;
      read_address = i[2:0];
      @(posedge clk25);
      #1;
      if (!read_valid || read_data !== Samples)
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
    run_lclk = 0;
    repeat (24) @(negedge clk25);
    if (record_available || read_valid || permit25) $fatal(1, "quarantined record escaped");
    if (!training_failed) $fatal(1, "lost LCLK did not invalidate training");
    run_lclk = 1;
    repeat (24) @(negedge clk25);
    rearm25 = 1;
    @(negedge clk25);
    rearm25 = 0;
    if (permit25 || record_available) $fatal(1, "stale training allowed rearm");
    qualify(9);
    if (!permit25 || record_available)
      $fatal(1, "fresh training did not restore an empty capture path");

    // With the receive clock stopped, changing reset ownership must not
    // reopen the bridge or restart a held training request.
    @(negedge clk25);
    run_lclk = 0;
    reset_adc_rx = 1;
    training_request = 1;
    @(negedge clk25);
    rst25 = 1;
    @(negedge clk25);
    reset_adc_rx = 0;
    repeat (2) @(negedge clk25);
    rst25 = 0;
    repeat (8) begin
      @(negedge clk25);
      if (training_ready || training_done || permit25 || record_available)
        $fatal(1, "stopped receiver released reset or replayed a request");
    end
    run_lclk = 1;
    repeat (12) @(negedge clk25);
    if (training_ready || training_done || permit25 || record_available)
      $fatal(1, "held request escaped reset after LCLK resumed");
    training_request = 0;
    qualify(10);
    @(negedge clk25);
    run_lclk = 0;
    force dut.input_stage.delay_rdy = 1'b0;
    #1;
    if (rearm_ready25 || permit25 || record_available || read_valid || !training_failed)
      $fatal(1, "RDY loss failed to inhibit an armed session with LCLK halted");
    repeat (12) @(negedge clk25);
    release dut.input_stage.delay_rdy;
    run_lclk = 1;
    wait (dut.calibrated25);
    if (!training_failed || training_ready || permit25)
      $fatal(1, "RDY recovery reused stale eye");
    qualify(11);
    $display("PASS Scope LVDS capture: calibrated training, bank read, FCLK/LCLK/RDY loss and fresh rearm");
    $finish;
  end
  initial begin
    #1000000;
    $fatal(1, "simulation timed out");
  end
endmodule
