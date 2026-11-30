`default_nettype none

// Write-only Rev. A UHSIF endpoint. An entire packet must retire before
// its decision reaches the audio clock domain.
module kelvin_audio_endpoint #(
    parameter integer HEARTBEAT_CYCLES = 49152
) (
    input wire pclk, pclk_reset, audio_clk, audio_reset,
    input wire cs_n, wr_n, rd_n, oe_n, eop_n,
    input wire [1:0] sel,
    input wire [15:0] data,
    output wire rdne, wrnf,
    output wire kelvin_i2s_bclk, kelvin_i2s_lrclk, kelvin_i2s_din
);
    localparam logic [15:0] CLOSED_HEARTBEAT = 16'h4b01;
    typedef enum logic [1:0] {Offer, Receive, Recover} receive_state_t;
    receive_state_t state = Offer;
    wire bus_idle = cs_n && wr_n && rd_n && oe_n && eop_n;

    // Encode each decision as a toggle on its own synchronized channel.
    // Only one request can be outstanding across both channels.
    logic closed_request = 1'b0, closed_ack = 1'b0;
    logic mute_request = 1'b0, mute_ack = 1'b0;
    wire closed_request_sync, closed_ack_sync, mute_request_sync, mute_ack_sync;
    sync_bit closed_request_cdc (.clk(audio_clk), .d(closed_request), .q(closed_request_sync));
    sync_bit mute_request_cdc (.clk(audio_clk), .d(mute_request), .q(mute_request_sync));
    sync_bit closed_ack_cdc (.clk(pclk), .d(closed_ack), .q(closed_ack_sync));
    sync_bit mute_ack_cdc (.clk(pclk), .d(mute_ack), .q(mute_ack_sync));

    wire decision_pending = closed_request != closed_ack_sync || mute_request != mute_ack_sync;
    wire reserve = state == Offer && bus_idle && !decision_pending;
    wire endpoint_ready, protocol_error, rx_valid, rx_count;
    wire invalid_controls = !cs_n && (!rd_n || !oe_n || !eop_n || sel != 2'b01);
    wire reject_packet = protocol_error || invalid_controls;
    wire [15:0] rx_word;
    logic packet_closed;
    assign rdne = 1'b0;
    assign wrnf = !pclk_reset && state == Receive && endpoint_ready;

    uhsif_fpga_slave #(.Capacity(1)) endpoint (
        .pclk(pclk), .reset(pclk_reset || state == Recover),
        .cs_n(cs_n), .wr_n(wr_n), .rd_n(rd_n), .oe_n(oe_n),
        .eop_n(eop_n), .sel(sel), .pad_in(data), .pad_out(), .pad_drive(),
        .rdne(), .wrnf(endpoint_ready), .reserve_rx(reserve), .reserve_tx(1'b0),
        .tx_words(1'b0), .tx_word(16'b0), .tx_index(), .rx_index(rx_count),
        .rx_word(rx_word), .rx_valid(rx_valid), .rx_empty(), .protocol_error(protocol_error),
        .tx_prefetch_advance()
    );

    always @(posedge pclk or posedge pclk_reset) begin
        if (pclk_reset) begin
            state <= Offer;
            closed_request <= 1'b0;
            mute_request <= 1'b0;
            packet_closed <= 1'b0;
        end else begin
            if (rx_valid)
                packet_closed <= rx_word == CLOSED_HEARTBEAT;
            case (state)
                Offer: if (reserve) state <= Receive;
                Receive: begin
                    if (reject_packet || (!endpoint_ready && bus_idle)) begin
                        // Empty, unknown and malformed packets all mute.
                        if (!reject_packet && rx_count && packet_closed)
                            closed_request <= ~closed_request;
                        else
                            mute_request <= ~mute_request;
                        if (reject_packet) state <= Recover;
                        else state <= Offer;
                    end
                end
                Recover: if (bus_idle) state <= Offer;
                default: state <= Recover;
            endcase
        end
    end

    logic heartbeat = 1'b0, continuity_closed = 1'b0;
    always @(posedge audio_clk or posedge audio_reset) begin
        if (audio_reset) begin
            closed_ack <= 1'b0;
            mute_ack <= 1'b0;
            heartbeat <= 1'b0;
            continuity_closed <= 1'b0;
        end else begin
            heartbeat <= 1'b0;
            closed_ack <= closed_request_sync;
            mute_ack <= mute_request_sync;
            if (mute_request_sync != mute_ack) begin
                continuity_closed <= 1'b0;
            end else if (closed_request_sync != closed_ack) begin
                continuity_closed <= 1'b1;
                heartbeat <= 1'b1;
            end
        end
    end

    wire bclk, lrclk, din;
    assign kelvin_i2s_bclk = !audio_reset && bclk;
    assign kelvin_i2s_lrclk = !audio_reset && lrclk;
    assign kelvin_i2s_din = !audio_reset && din;

    kelvin_i2s_tone #(.HEARTBEAT_CYCLES(HEARTBEAT_CYCLES)) tone (
        .audio_clk(audio_clk), .audio_reset(audio_reset), .heartbeat_valid(heartbeat),
        .continuity_closed(continuity_closed), .kelvin_i2s_bclk(bclk),
        .kelvin_i2s_lrclk(lrclk), .kelvin_i2s_din(din)
    );
endmodule

`default_nettype wire
