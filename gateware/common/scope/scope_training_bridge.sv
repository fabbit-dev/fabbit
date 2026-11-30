`default_nettype none

// One ordered training transaction per reset. The controller sends each
// phase after its SPI transition. All command and result ports use clk25.
module scope_training_bridge #(
    parameter int TimeoutTicks = 25000,
    parameter int DrainWords = 32
) (
    input wire clk25, rst25, fault25,
    input wire request,
    input wire [1:0] phase,
    output wire ready,
    output logic done,
    output logic failed,
    output wire trained25,
    input wire clk_word, rst_word,
    input wire sync_pattern_ok, sync_ok,
    output wire reset_alignment,
    output wire verify_sync, verify_custom,
    output wire training_complete
);
  localparam logic [1:0] Sync = 2'd0, Custom = 2'd1, Normal = 2'd2;
  localparam int Tw = TimeoutTicks > 1 ? $clog2(TimeoutTicks + 1) : 1;
  localparam int Dw = DrainWords > 0 ? $clog2(DrainWords + 1) : 1;
  wire reset_all = rst25 || rst_word;
  wire ctl_reset, rx_reset, ctl_up, rx_up;
  reset_sync ctl_sync (.clk(clk25), .rst_in(reset_all), .rst_out(ctl_reset));
  reset_sync rx_sync (.clk(clk_word), .rst_in(reset_all), .rst_out(rx_reset));
  sync_bit ctl_ready_sync (.clk(clk_word), .d(!ctl_reset), .q(ctl_up));
  sync_bit rx_ready_sync (.clk(clk25), .d(!rx_reset), .q(rx_up));
  wire reset_ctl = ctl_reset || !rx_up;
  wire reset_rx = rx_reset || !ctl_up;

  logic request_last, waiting;
  logic [1:0] expected;
  logic [Tw-1:0] elapsed;
  logic request_toggle, ack_toggle;
  wire request_rx, ack_ctl;
  sync_bit request_sync (.clk(clk_word), .d(request_toggle), .q(request_rx));
  sync_bit ack_sync (.clk(clk25), .d(ack_toggle), .q(ack_ctl));
  wire busy = request_toggle != ack_ctl;
  wire valid = request_rx != ack_toggle;
  wire complete;
  assign ready = !reset_ctl && !fault25 && !failed && !waiting && !busy
                 && !request_last && expected != 2'd3;
  assign trained25 = !reset_ctl && !fault25 && !failed && expected == 2'd3;
  wire fresh = request && !request_last;
  wire send = fresh && ready && phase == expected;

  always_ff @(posedge clk25) begin
    done <= 1'b0;
    request_last <= request;
    if (reset_ctl) begin
      expected <= Sync;
      request_toggle <= 1'b0;
      waiting <= 1'b0;
      elapsed <= '0;
      failed <= 1'b0;
      request_last <= 1'b1;
    end else if (fault25 || (fresh && !send) ||
                 (waiting && busy && elapsed == Tw'(TimeoutTicks - 1))) begin
      failed <= 1'b1;
      waiting <= 1'b0;
    end else if (send) begin
      request_toggle <= !request_toggle;
      waiting <= 1'b1;
      elapsed <= '0;
    end else if (waiting) begin
      if (!busy) begin
        done <= 1'b1;
        waiting <= 1'b0;
        expected <= expected + 1'b1;
      end else
        elapsed <= elapsed + 1'b1;
    end
  end

  logic [1:0] active_phase, next_phase;
  logic applied, active_request;
  logic [Dw-1:0] normal_words;
  logic complete_word;
  wire control_failed;
  // failed latches fault25 on clk25. Keep the raw fault veto in clk25.
  sync_bit fault_sync (.clk(clk_word), .d(failed), .q(control_failed));
  assign reset_alignment = reset_rx || control_failed;
  assign verify_sync = !reset_rx && !control_failed && active_phase == Sync;
  assign verify_custom = !reset_rx && !control_failed && active_phase == Custom;
  assign complete = !reset_rx && valid && applied && !control_failed &&
                    ((active_phase == Sync && sync_pattern_ok) ||
                     (active_phase == Custom && sync_ok) ||
                     (active_phase == Normal && sync_ok && normal_words == Dw'(DrainWords)));
  assign training_complete = !reset_rx && !control_failed && complete_word && sync_ok;

  always_ff @(posedge clk_word) begin
    if (reset_rx || control_failed) begin
      ack_toggle <= 1'b0;
      next_phase <= Sync;
      active_phase <= 2'd3;
      applied <= 1'b0;
      active_request <= 1'b0;
      normal_words <= '0;
      complete_word <= 1'b0;
    end else if (!valid || complete) begin
      applied <= 1'b0;
      if (complete) begin
        ack_toggle <= active_request;
        next_phase <= next_phase + 1'b1;
        if (active_phase == Normal)
          complete_word <= 1'b1;
        // Disable the outgoing comparator before acknowledging the phase:
        // the controller can immediately change the ADC data over SPI.
        active_phase <= 2'd3;
      end else if (!sync_ok)
        complete_word <= 1'b0;
    end else if (!applied) begin
      active_phase <= next_phase;
      active_request <= request_rx;
      applied <= 1'b1;
      normal_words <= '0;
    end else if (active_phase == Normal) begin
      if (!sync_ok)
        normal_words <= '0;
      else if (normal_words != Dw'(DrainWords))
        normal_words <= normal_words + 1'b1;
    end
  end
endmodule
