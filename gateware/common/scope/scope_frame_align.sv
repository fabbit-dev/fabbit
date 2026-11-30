`default_nettype none

// One word per deserializer clock. Bit zero is the earliest sample in every
// lane. Lane zero through seven are D1A, D1B, D2A, D2B, D3A, D3B, D4A, D4B.
module scope_frame_align #(
    parameter bit ExternalTraining = 1'b0
) (
    input  wire        clk_word,
    input  wire        rst,
    input  wire [7:0]  frame_bits,
    input  wire [63:0] lane_bits,
    // Assert after the ADC alignment pattern 0x0b is settled in LSB-first mode.
    input  wire        verify_sync,
    // Assert after the ADC's complementary custom pattern 0xf4 is settled.
    input  wire        verify_custom,
    input  wire        externally_trained,
    // Controller asserts after clearing test mode and draining transition data.
    input  wire        capture_enabled,
    output wire        frame_progress,
    output wire        sync_pattern_ok,
    output wire        sync_ok,
    output wire        frame_valid,
    output logic [63:0] frame_data
);
  logic [7:0] previous_frame;
  logic [63:0] previous_lanes;
  logic have_previous;
  logic [2:0] offset, prior_offset;
  logic marker_valid;
  logic [1:0] consecutive;
  logic trained;
  logic sync_seen;
  logic was_sync, was_custom;
  wire [15:0] frame_window = {frame_bits, previous_frame};

  // FCLKP starts HIGH at D0. Require four high and four low bit times.
  always @* begin
    marker_valid = 1'b0;
    offset = 3'd0;
    for (int i = 0; i < 8; i++) begin
      if (frame_bits == previous_frame && frame_window[i +: 8] == 8'h0f) begin
        marker_valid = 1'b1;
        offset = i[2:0];
      end
    end
  end

  for (genvar lane = 0; lane < 8; lane++) begin : g_align
    wire [15:0] bits_window = {lane_bits[lane*8 +: 8], previous_lanes[lane*8 +: 8]};
    assign frame_data[lane*8 +: 8] = bits_window[{1'b0,offset} +: 8];
  end

  wire aligned = have_previous && marker_valid && offset == prior_offset;
  assign frame_progress = !rst && aligned;
  wire training = verify_sync || verify_custom;
  wire pattern_matches = verify_sync ? frame_data == {8{8'h0b}}
                                    : frame_data == {8{8'hf4}};
  wire valid_phase = !training || (verify_sync != verify_custom && pattern_matches);
  assign sync_pattern_ok = !rst && was_sync && verify_sync && aligned && valid_phase && sync_seen;
  wire qualified = ExternalTraining ? externally_trained : trained;
  assign sync_ok = !rst && qualified && aligned && valid_phase && (!verify_custom || was_custom);
  assign frame_valid = sync_ok && capture_enabled && !training;

  always_ff @(posedge clk_word) begin
    previous_frame <= frame_bits;
    previous_lanes <= lane_bits;
    if (rst) begin
      have_previous <= 1'b0;
      prior_offset <= '0;
      consecutive <= '0;
      trained <= 1'b0;
      sync_seen <= 1'b0;
      was_sync <= 1'b0;
      was_custom <= 1'b0;
    end else begin
      have_previous <= 1'b1;
      prior_offset <= offset;
      was_sync <= verify_sync;
      was_custom <= verify_custom;
      if (!aligned || !valid_phase) begin
        trained <= 1'b0;
        consecutive <= '0;
        if (!verify_custom || !aligned || verify_sync)
          sync_seen <= 1'b0;
      end else if (verify_sync) begin
        if (!was_sync) begin
          sync_seen <= 1'b0;
          consecutive <= 2'd1;
        end else if (&consecutive)
          sync_seen <= 1'b1;
        else
          consecutive <= consecutive + 1'b1;
        trained <= 1'b0;
      end else if (verify_custom && sync_seen) begin
        if (!was_custom) begin
          consecutive <= 2'd1;
          trained <= 1'b0;
        end else if (&consecutive)
          trained <= 1'b1;
        else
          consecutive <= consecutive + 1'b1;
      end else begin
        consecutive <= '0;
        if (was_custom)
          sync_seen <= 1'b0;
      end
    end
  end
endmodule
