`default_nettype none

// Connects the word-wide LVDS receiver to the capture memory. Configuration
// and capture request inputs belong to the domains indicated below.
module scope_capture #(
    parameter int Depth = 1024,
    parameter int GuardTicks = 12,
    parameter int TrainingTimeoutTicks = 25000,
    parameter int TrainingDrainWords = 32,
    parameter bit ExternalTraining = 1'b0,
    localparam int Aw = $clog2(Depth)
) (
    input wire clk_word, rst_word,
    input wire [7:0] frame_bits,
    input wire [63:0] lane_bits,
    input wire capture_enabled,
    output wire sync_pattern_ok,
    output wire sync_ok,
    input wire begin_capture,
    input wire [31:0] capture_epoch, capture_sequence,
    output wire capture_busy,

    input wire clk25, rst25, rearm25, fault25,
    input wire training_request,
    input wire [1:0] training_phase,
    output wire training_ready, training_done, training_failed,
    input wire externally_trained25, buffer_reset_request,
    output wire frame_progress, loss_after_permit,
    output wire [63:0] aligned_frame,
    output wire rearm_ready25, permit25,
    input wire start_epoch,
    input wire [31:0] new_epoch,
    output wire epoch_accepted,
    output wire record_available,
    input wire release_record, read_word,
    input wire [Aw-1:0] read_address,
    output wire read_valid,
    output wire [63:0] read_data
);
  wire frame_valid;
  wire alignment_reset, verify_sync, verify_custom, training_complete, trained25;
  logic previous_rearm;
  always_ff @(posedge clk25)
    if (rst25)
      previous_rearm <= 1'b1;
    else
      previous_rearm <= rearm25;
  wire fresh_rearm = rearm25 && !previous_rearm;

  logic was_permitted, lost_permit;
  assign loss_after_permit = lost_permit;
  // The word domain receives a registered level. Publication continues to
  // use the immediate watchdog result in its own clk25 domain.
  always_ff @(posedge clk25) begin
    if (rst25) begin
      was_permitted <= 1'b0;
      lost_permit <= 1'b0;
    end else begin
      was_permitted <= permit25;
      lost_permit <= was_permitted && !permit25;
    end
  end
  if (ExternalTraining) begin : g_external
    assign alignment_reset = rst_word;
    assign {verify_sync, verify_custom, training_ready, training_done, training_failed} = '0;
    assign trained25 = externally_trained25 && !fault25;
    logic trained_sync_source = 1'b0;
    always_ff @(posedge clk25)
      trained_sync_source <= trained25;
    sync_bit qualified_sync (.clk(clk_word), .d(trained_sync_source), .q(training_complete));
  end else begin : g_internal
    scope_training_bridge #(.TimeoutTicks(TrainingTimeoutTicks),
                            .DrainWords(TrainingDrainWords)) training (
        .clk25(clk25), .rst25(rst25), .fault25(fault25 || lost_permit),
        .request(training_request), .phase(training_phase), .ready(training_ready),
        .done(training_done), .failed(training_failed), .trained25(trained25),
        .clk_word(clk_word), .rst_word(rst_word), .sync_pattern_ok(sync_pattern_ok),
        .sync_ok(sync_ok), .reset_alignment(alignment_reset), .verify_sync(verify_sync),
        .verify_custom(verify_custom), .training_complete(training_complete)
    );
  end

  scope_receiver_guard #(.ExternalTraining(ExternalTraining)) receiver (
      .clk_word(clk_word), .rst_word(alignment_reset), .frame_bits(frame_bits),
      .lane_bits(lane_bits), .verify_sync(verify_sync), .verify_custom(verify_custom),
      .externally_trained(training_complete), .frame_progress(frame_progress),
      .capture_enabled(capture_enabled && training_complete), .sync_pattern_ok(sync_pattern_ok),
      .sync_ok(sync_ok), .frame_valid(frame_valid),
      .frame_data(aligned_frame), .clk25(clk25), .rst25(rst25), .rearm25(fresh_rearm && trained25),
      .fault25(!trained25), .rearm_ready25(rearm_ready25), .permit25(permit25)
  );

  wire permitted_word, buffer_busy;
  sync_bit permit_cdc (.clk(clk_word), .d(was_permitted), .q(permitted_word));
  assign capture_busy = buffer_busy || !permitted_word || !frame_valid;

  // Consume edges even while busy. A held request must not start a new
  // capture after a bank is released or the receiver recovers.
  logic previous_request;
  always_ff @(posedge clk_word)
    if (alignment_reset)
      previous_request <= 1'b1;
    else
      previous_request <= begin_capture;
  wire start_capture = begin_capture && !previous_request && !capture_busy;

  logic previous_epoch_request;
  always_ff @(posedge clk25)
    if (rst25)
      previous_epoch_request <= 1'b1;
    else
      previous_epoch_request <= start_epoch;
  wire start_fresh_epoch = start_epoch && !previous_epoch_request;

  scope_capture_buffer #(
      .Depth(Depth), .GuardTicks(GuardTicks), .SharedReset(ExternalTraining)
  ) buffer (
      .clk_word(clk_word), .rst_word(rst_word), .shared_reset_request(buffer_reset_request),
      .begin_capture(start_capture),
      .capture_epoch(capture_epoch), .capture_sequence(capture_sequence),
      .frame_valid(frame_valid && permitted_word), .frame_data(aligned_frame),
      .capture_busy(buffer_busy), .clk25(clk25), .rst25(rst25), .permit(permit25),
      .start_epoch(start_fresh_epoch), .new_epoch(new_epoch), .epoch_accepted(epoch_accepted),
      .record_available(record_available), .release_record(release_record),
      .read_word(read_word), .read_address(read_address), .read_valid(read_valid),
      .read_data(read_data)
  );
endmodule
