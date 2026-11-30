`default_nettype none

module scope_clock_watchdog #(
    // Six for 375 MHz LCLK, four for the divided 93.75 MHz word clock.
    parameter int LaneCounterBits = 6
) (
    input  wire clk25,
    input  wire rst25,
    input  wire lclk,
    input  wire rst_lclk,
    // One pulse per qualified FCLK rising edge, already in the LCLK domain.
    input  wire frame_edge,
    // Synchronous to clk25. Rearm is a pulse from a qualified new startup.
    input  wire rearm,
    input  wire fault_now,
    output wire rearm_ready, permit
);
  // At 375 MHz LCLK and 93.75 MHz FCLK both heartbeats change every
  // 85.33 ns. The destination has two nominal samples per level.
  logic [LaneCounterBits-1:0] lane_edges;
  logic [3:0] frame_edges;
  always_ff @(posedge lclk) begin
    if (rst_lclk) begin
      lane_edges <= '0;
      frame_edges <= '0;
    end else begin
      lane_edges <= lane_edges + 1'b1;
      if (frame_edge)
        frame_edges <= frame_edges + 1'b1;
    end
  end

  wire lane_beat, frame_beat;
  sync_bit lane_sync (.clk(clk25), .d(lane_edges[LaneCounterBits-1]), .q(lane_beat));
  sync_bit frame_sync (.clk(clk25), .d(frame_edges[3]), .q(frame_beat));

  localparam logic [2:0] Timeout = 3'd6;
  logic lane_last, frame_last, fault_latched;
  logic [2:0] lane_age, frame_age;
  wire lane_expired = lane_beat == lane_last && lane_age >= Timeout - 3'd1;
  wire frame_expired = frame_beat == frame_last && frame_age >= Timeout - 3'd1;
  wire invalid = rst25 || fault_now || lane_expired || frame_expired;
  assign rearm_ready = !invalid;
  assign permit = rearm_ready && !fault_latched;

  always_ff @(posedge clk25) begin
    if (rst25) begin
      lane_last <= lane_beat;
      frame_last <= frame_beat;
      lane_age <= Timeout;
      frame_age <= Timeout;
      fault_latched <= 1'b1;
    end else begin
      lane_last <= lane_beat;
      frame_last <= frame_beat;
      if (lane_beat != lane_last)
        lane_age <= '0;
      else if (lane_age < Timeout)
        lane_age <= lane_age + 1'b1;
      if (frame_beat != frame_last)
        frame_age <= '0;
      else if (frame_age < Timeout)
        frame_age <= frame_age + 1'b1;
      if (invalid)
        fault_latched <= 1'b1;
      else if (rearm)
        fault_latched <= 1'b0;
    end
  end
endmodule
