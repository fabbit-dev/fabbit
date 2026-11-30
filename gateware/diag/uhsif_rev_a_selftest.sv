`default_nettype none

// Standalone Rev. A diagnostic. There are no outputs outside the UHSIF bus.
module uhsif_rev_a_selftest #(
    parameter integer AddrBits = 10
) (
    input wire pclk, cs_n, wr_n, rd_n, oe_n, eop_n,
    input wire [1:0] sel,
    inout wire [15:0] data,
    output wire rdne, wrnf
);
    localparam integer PacketWords = 1 << AddrBits;
    localparam [2:0] OfferRX = 0, WaitRX = 1, EndRX = 2, WaitTX = 3, EndTX = 4;
    // PCLK and all bus pins are in bank 14. Use its regional clock network
    // to reduce pad-to-register insertion delay and return-path latency.
    wire pclk_in, bus_clk;
    IBUF pclk_buffer (.I(pclk), .O(pclk_in));
    BUFR #(.BUFR_DIVIDE("BYPASS"), .SIM_DEVICE("7SERIES")) pclk_region (
        .I(pclk_in), .O(bus_clk), .CE(1'b1), .CLR(1'b0)
    );
    reg [3:0] startup = 4'b1111;
    wire reset = startup[3];
    always @(posedge bus_clk) startup <= {startup[2:0], 1'b0};

    reg [2:0] state;
    wire rx_valid, pad_drive, protocol_error, tx_ready, rx_ready, tx_prefetch_advance;
    assign rdne = !reset && tx_ready;
    assign wrnf = !reset && rx_ready;
    wire [15:0] rx_word, pad_out;
    wire [AddrBits:0] rx_index;
    wire offer_rx = cs_n && state == OfferRX && !protocol_error;
    wire offer_tx = cs_n && state == EndRX && !wrnf && rx_index != 0 && !protocol_error;
    assign data = pad_drive ? pad_out : 16'hzzzz;

    reg [15:0] payload [0:PacketWords-1];
    reg [AddrBits-1:0] prefetch_index;
    reg [15:0] ram_word;
    (* IOB = "TRUE" *) reg [15:0] tx_word;
    always @(posedge bus_clk) begin
        if (rx_valid) payload[rx_index[AddrBits-1:0]] <= rx_word ^ 16'ha55a;
        if (!rdne) prefetch_index <= 0;
        else if (tx_prefetch_advance) prefetch_index <= prefetch_index + 1'b1;
        // The two protocol wait cycles cover RAM read and pad register latency.
        // Unused reads after the packet end are masked by the endpoint's OE.
        ram_word <= payload[prefetch_index];
        tx_word <= ram_word;
    end

    always @(posedge bus_clk) begin
        if (reset) state <= OfferRX;
        else case (state)
            OfferRX: if (offer_rx) state <= WaitRX;
            WaitRX: if (wrnf) state <= EndRX;
            EndRX: if (!wrnf && cs_n) state <= rx_index == 0 ? OfferRX : WaitTX;
            WaitTX: if (rdne) state <= EndTX;
            EndTX: if (!rdne && cs_n) state <= OfferRX;
            default: state <= OfferRX;
        endcase
    end

    uhsif_fpga_slave #(.Capacity(PacketWords)) endpoint (
        .pclk(bus_clk), .reset(reset), .cs_n(cs_n), .wr_n(wr_n), .rd_n(rd_n),
        .oe_n(oe_n), .eop_n(eop_n), .sel(sel),
        .pad_in(data), .pad_out(pad_out), .pad_drive(pad_drive),
        .rdne(tx_ready), .wrnf(rx_ready), .reserve_rx(offer_rx), .reserve_tx(offer_tx),
        .tx_words(rx_index), .tx_word(tx_word), .tx_index(), .rx_index(rx_index),
        .tx_prefetch_advance(tx_prefetch_advance),
        .rx_word(rx_word), .rx_valid(rx_valid), .rx_empty(), .protocol_error(protocol_error)
    );
endmodule
`default_nettype wire
