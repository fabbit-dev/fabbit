`default_nettype none

module scope_receiver_guard #(
    parameter bit ExternalTraining = 1'b0
) (
    input  wire        clk_word,
    input  wire        rst_word,
    input  wire [7:0]  frame_bits,
    input  wire [63:0] lane_bits,
    input  wire        verify_sync,
    input  wire        verify_custom,
    input  wire        externally_trained,
    input  wire        capture_enabled,
    output wire        sync_pattern_ok,
    output wire        sync_ok,
    output wire        frame_progress,
    output wire        frame_valid,
    output wire [63:0] frame_data,

    input  wire        clk25,
    input  wire        rst25,
    // Pulse only after the new startup is qualified in both domains.
    input  wire        rearm25,
    input  wire        fault25,
    output wire        rearm_ready25, permit25
);
  wire aligned_frame_valid;
  scope_frame_align #(.ExternalTraining(ExternalTraining)) align (
      .clk_word(clk_word), .rst(rst_word), .frame_bits(frame_bits),
      .lane_bits(lane_bits), .verify_sync(verify_sync), .verify_custom(verify_custom),
      .externally_trained(externally_trained),
      .capture_enabled(capture_enabled), .frame_progress(frame_progress),
      .sync_pattern_ok(sync_pattern_ok), .sync_ok(sync_ok),
      .frame_valid(aligned_frame_valid), .frame_data(frame_data)
  );

  // After capture is requested, even one missing word is sticky until a new
  // local reset. A two-flop synchronizer alone could miss a one-word pulse.
  logic word_fault, word_ready;
  always_ff @(posedge clk_word) begin
    if (rst_word) begin
      word_fault <= 1'b0;
      word_ready <= 1'b0;
    end else begin
      if (capture_enabled && !aligned_frame_valid)
        word_fault <= 1'b1;
      word_ready <= aligned_frame_valid && !word_fault;
    end
  end

  assign frame_valid = aligned_frame_valid && !word_fault;

  wire word_ready25;
  sync_bit word_ready_sync (.clk(clk25), .d(word_ready), .q(word_ready25));
  scope_clock_watchdog #(.LaneCounterBits(4)) watchdog (
      .clk25(clk25), .rst25(rst25), .lclk(clk_word), .rst_lclk(rst_word),
      .frame_edge(frame_progress), .rearm(rearm25 && word_ready25),
      .fault_now(fault25 || !word_ready25), .rearm_ready(rearm_ready25), .permit(permit25)
  );
endmodule
