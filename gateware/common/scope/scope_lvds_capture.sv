`default_nettype none

module scope_lvds_capture #(
    parameter int Depth = 1024,
    localparam int Aw = $clog2(Depth)
) (
    input wire lclk_p, lclk_n, fclk_p, fclk_n,
    input wire [7:0] data_p, data_n,
    input wire reset_adc_rx,
    output wire clk_word,
    input wire capture_enabled,
    output wire sync_pattern_ok, sync_ok,
    input wire begin_capture,
    input wire [31:0] capture_epoch, capture_sequence,
    output wire capture_busy,

    input wire clk25, rst25, rearm25, fault25,
    input wire training_request,
    input wire [1:0] training_phase,
    output wire training_ready, training_done, training_failed,
    output wire rearm_ready25, permit25,
    input wire start_epoch,
    input wire [31:0] new_epoch,
    output wire epoch_accepted, record_available,
    input wire release_record, read_word,
    input wire [Aw-1:0] read_address,
    output wire read_valid,
    output wire [63:0] read_data
);
  wire [7:0] frame_bits;
  wire [63:0] lane_bits;
  wire rst_word, buffer_reset_request, calibrated25, tap_ready, tap_request, tap_applied;
  wire [4:0] tap_value;
  wire frame_progress, trained25, loss_after_permit;
  wire [63:0] aligned_frame;
  wire reset = reset_adc_rx || rst25;
  scope_lvds_cal_rx input_stage (
      .clk25(clk25), .reset(reset), .calibrated25(calibrated25),
      .lclk_p(lclk_p), .lclk_n(lclk_n), .fclk_p(fclk_p), .fclk_n(fclk_n),
      .data_p(data_p), .data_n(data_n),
      .tap_ready(tap_ready), .tap_request(tap_request), .tap_value(tap_value),
      .tap_applied(tap_applied), .applied_value(),
      .clk_word(clk_word), .rst_word(rst_word), .reset_request(buffer_reset_request),
      .frame_bits(frame_bits), .lane_bits(lane_bits)
  );

  scope_eye_scan eye (
      .clk25(clk25), .reset(reset), .fault25(fault25 || loss_after_permit),
      .request(training_request), .phase(training_phase), .ready(training_ready),
      .done(training_done), .failed(training_failed), .trained25(trained25),
      .calibrated25(calibrated25), .tap_ready(tap_ready), .tap_applied(tap_applied),
      .tap_request(tap_request), .tap_value(tap_value),
      .clk_word(clk_word), .rst_word(rst_word), .frame_progress(frame_progress),
      .frame_data(aligned_frame), .sync_pattern_ok(sync_pattern_ok)
  );

  scope_capture #(.Depth(Depth), .ExternalTraining(1'b1)) capture (
      .clk_word(clk_word), .rst_word(rst_word), .frame_bits(frame_bits), .lane_bits(lane_bits),
      .capture_enabled(capture_enabled), .sync_pattern_ok(), .sync_ok(sync_ok),
      .begin_capture(begin_capture), .capture_epoch(capture_epoch),
      .capture_sequence(capture_sequence), .capture_busy(capture_busy),
      .clk25(clk25), .rst25(rst25), .rearm25(rearm25), .fault25(fault25),
      .training_request(1'b0), .training_phase(2'b00),
      .training_ready(), .training_done(), .training_failed(),
      .externally_trained25(trained25), .frame_progress(frame_progress),
      .buffer_reset_request(buffer_reset_request),
      .aligned_frame(aligned_frame), .loss_after_permit(loss_after_permit),
      .rearm_ready25(rearm_ready25), .permit25(permit25),
      .start_epoch(start_epoch), .new_epoch(new_epoch),
      .epoch_accepted(epoch_accepted), .record_available(record_available),
      .release_record(release_record), .read_word(read_word), .read_address(read_address),
      .read_valid(read_valid), .read_data(read_data)
  );
endmodule
