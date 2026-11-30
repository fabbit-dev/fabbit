`timescale 1ns/1ps
`default_nettype none

module tb_scope_eye_scan;
  logic clk25 = 0, clk_word = 0, run_lclk = 1;
  always #20 clk25 = !clk25;
  always #5.333 if (run_lclk) clk_word = !clk_word;
  logic reset = 1, fault25 = 0, request = 1;
  logic [1:0] phase = 0;
  wire ready, done, failed, trained25, sync_pattern_ok;
  logic calibrated25 = 0, tap_applied = 0;
  wire tap_request;
  wire [4:0] tap_value;
  logic [4:0] active_tap;
  logic [7:0] loads = 0;
  logic [31:0] good_sync, good_custom;
  logic force_bad_recheck = 0;
  wire rst_word = reset || tap_request || tap_applied;
  wire frame_progress = !rst_word;
  wire correct_pattern = phase == 0 ? good_sync[active_tap] : good_custom[active_tap];
  wire [63:0] frame_data = !correct_pattern || (force_bad_recheck && loads >= 65) ?
       64'hdead_beef_a1a1_a1a1 : (phase == 0 ? {8{8'h0b}} : {8{8'hf4}});

  scope_eye_scan #(.EyeWords(8), .SettleWords(4), .NormalWords(8), .TimeoutTicks(2000)) dut (
      .clk25(clk25), .reset(reset), .fault25(fault25), .request(request), .phase(phase),
      .ready(ready), .done(done), .failed(failed), .trained25(trained25),
      .calibrated25(calibrated25), .tap_ready(calibrated25), .tap_applied(tap_applied),
      .tap_request(tap_request), .tap_value(tap_value), .clk_word(clk_word), .rst_word(rst_word),
      .frame_progress(frame_progress), .frame_data(frame_data), .sync_pattern_ok(sync_pattern_ok)
  );

  always_ff @(posedge clk25) begin
    tap_applied <= tap_request;
    if (reset) loads <= '0;
    else if (tap_request) begin
      loads <= loads + 1'b1;
      active_tap <= tap_value;
    end
  end

  task automatic clock_reset;
    @(negedge clk25);
    reset = 1;
    calibrated25 = 0;
    repeat(8) @(negedge clk25);
    reset = 0;
    @(negedge clk25);
    calibrated25 = 1;
  endtask

  task automatic submit(input logic [1:0] req_phase);
    wait(ready);
    @(negedge clk25);
    phase = req_phase;
    request = 1;
    @(negedge clk25);
    request = 0;
    wait(done || failed);
    @(negedge clk25);
  endtask

  task automatic check_routed_eye(input logic [31:0] taps, input logic [4:0] center);
    clock_reset();
    good_sync = taps;
    good_custom = taps;
    submit(0);
    submit(1);
    if (failed || loads != 65 || active_tap != center || trained25)
      $fatal(1, "routed eye %h selected tap %0d, expected %0d", taps, active_tap, center);
    submit(2);
    if (failed || !trained25) $fatal(1, "routed eye %h failed normal mode", taps);
  endtask

  initial begin
    good_sync = 32'hff8f_fc7f;
    good_custom = 32'hfe03_f81f;
    clock_reset();
    repeat(10) @(negedge clk25);
    if (ready || loads != 0 || trained25) $fatal(1, "held request armed");
    request = 0;
    submit(0);
    if (failed || loads != 32 || trained25) $fatal(1, "sync scan count or gating");
    submit(1);
    if (failed || loads != 65 || active_tap != 14 || trained25)
      $fatal(1, "intersection/center/tie-break or gating: tap %0d", active_tap);
    submit(2);
    if (failed || loads != 65 || !trained25) $fatal(1, "normal stage did not qualify");

    @(negedge clk25);
    run_lclk = 0;
    calibrated25 = 0;
    #1;
    if (!failed || trained25) $fatal(1, "raw calibration loss escaped while LCLK stopped");
    repeat(4) @(negedge clk25);
    calibrated25 = 1;
    if (!failed || trained25 || ready) $fatal(1, "calibration recovery reused old session");
    run_lclk = 1;

    check_routed_eye(32'h7c00_0000, 5'd28);
    check_routed_eye(32'h0000_007e, 5'd3);

    clock_reset();
    good_sync = 32'hf000_000f;
    good_custom = 32'hffff_ffff;
    submit(0);
    if (failed) $fatal(1,"first scan prematurely qualified/rejected");
    submit(1);
    if (!failed || trained25 || loads != 64) $fatal(1, "wrap at 31/0 counted as eye");

    clock_reset();
    good_sync = 32'h001f_0000;
    good_custom = 32'h001f_0000;
    force_bad_recheck = 1;
    submit(0);
    submit(1);
    if (!failed || trained25 || loads != 65) $fatal(1,"recheck failure ignored");
    force_bad_recheck = 0;

    clock_reset();
    run_lclk = 0;
    submit(0);
    if (!failed || trained25 || loads != 1) $fatal(1,"missing word clock did not time out");
    $display("PASS Scope eye scan: both masks, nonwrapping eye, recheck, timeout and fresh arm");
    $finish;
  end

  initial begin
    #300000;
    $fatal(1, "test timeout");
  end
endmodule
