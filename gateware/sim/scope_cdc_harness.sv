`default_nettype none
module scope_cdc_harness #(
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
    output wire read_parity
);
  wire [63:0] read_data;
  scope_lvds_capture #(.Depth(Depth)) dut (.*);
  assign read_parity = ^read_data;
endmodule
