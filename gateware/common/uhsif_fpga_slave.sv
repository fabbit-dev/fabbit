`default_nettype none

// Whole-packet reservation interface, synchronous to externally supplied PCLK.
// The application provides stable TX words indexed by tx_index and storage for
// every reserved RX word. Add CDC/FIFOs outside this module for other clocks.
module uhsif_fpga_slave #(
    parameter integer Capacity = 1024,
    parameter integer CountWidth = $clog2(Capacity + 1)
) (
    input wire pclk, reset, cs_n, wr_n, rd_n, oe_n, eop_n,
    input wire [1:0] sel,
    input wire [15:0] pad_in,
    output wire [15:0] pad_out,
    output wire pad_drive,
    output reg rdne, wrnf,
    input wire reserve_rx, reserve_tx,
    input wire [CountWidth-1:0] tx_words,
    input wire [15:0] tx_word,
    output reg [CountWidth-1:0] tx_index, rx_index,
    output wire [15:0] rx_word,
    output wire rx_valid, rx_empty,
    output reg protocol_error,
    output wire tx_prefetch_advance
);
    localparam logic [1:0] ReadLine = 0, WriteLine = 1;
    localparam logic [CountWidth-1:0] MaxWords = CountWidth'(Capacity);
    wire write_active = !cs_n && !wr_n && oe_n && rd_n && eop_n && sel == WriteLine;
    // Keep the pad path to two LUTs while retaining the combinational interlock.
    (* keep = "true" *) wire read_qualifiers = wr_n && eop_n && sel == ReadLine;
    wire read_active = !cs_n && !rd_n && !oe_n && read_qualifiers;
    wire empty_active = !cs_n && !eop_n && wr_n && rd_n && oe_n && sel == WriteLine;
    reg write_previous, read_previous, empty_previous;
    reg write_finish, read_finish, tx_available;
    reg [1:0] read_age;
    reg tx_window = 0;
    reg [CountWidth-1:0] reserved_words;

    assign rx_word = pad_in;
    assign rx_valid = !reset && write_active && wrnf && !write_finish && rx_index < MaxWords;
    assign rx_empty = !reset && empty_active && !empty_previous && wrnf && !write_finish;
    assign pad_out = tx_word;
    (* MAX_FANOUT = 8 *) wire pad_output_enable = !reset && read_active && tx_window;
    assign pad_drive = pad_output_enable;
    // Allow a pipelined packet store to advance during the two read wait cycles.
    assign tx_prefetch_advance = !reset && read_active && rdne && !read_finish &&
                                 (read_age < 2 || tx_available);

    always @(posedge pclk) begin
        if (reset) begin
            wrnf <= 0;
            rdne <= 0;
            rx_index <= 0;
            tx_index <= 0;
            reserved_words <= 0;
            read_age <= 0;
            write_previous <= 0;
            read_previous <= 0;
            empty_previous <= 0;
            write_finish <= 0;
            read_finish <= 0;
            tx_available <= 0;
            tx_window <= 0;
            protocol_error <= 0;
        end else begin
            write_previous <= write_active;
            read_previous <= read_active;
            empty_previous <= empty_active;
            write_finish <= (!write_active && write_previous) || (!empty_active && empty_previous);
            read_finish <= !read_active && read_previous;
            tx_window <= read_active && rdne && !read_finish && tx_available &&
                         (read_age == 1 || (read_age == 2 && tx_index + 1'b1 != reserved_words));
            if (write_finish) wrnf <= 0;
            if (read_finish) rdne <= 0;
            if (reserve_rx) begin
                if (cs_n && !wrnf && !write_finish && !write_previous && !empty_previous) begin
                    rx_index <= 0;
                    wrnf <= 1;
                end else protocol_error <= 1;
            end
            if (reserve_tx) begin
                if (cs_n && !rdne && !read_finish && !read_previous && tx_words != 0 && tx_words <= MaxWords) begin
                    tx_index <= 0;
                    reserved_words <= tx_words;
                    rdne <= 1;
                    tx_available <= 1;
                end else protocol_error <= 1;
            end
            if (rx_valid) rx_index <= rx_index + 1'b1;
            if (write_active && !rx_valid) protocol_error <= 1;
            if (empty_active && !empty_previous && !rx_empty) protocol_error <= 1;
            if (read_active) begin
                if (!rdne || read_finish || (read_age == 2 && !tx_available))
                    protocol_error <= 1;
                if (read_age < 2) read_age <= read_age + 1'b1;
                if (tx_window) begin
                    tx_index <= tx_index + 1'b1;
                    // Register the last-word decision to keep the counter
                    // comparison off the combinational path to pad enable.
                    if (tx_index + 1'b1 == reserved_words) tx_available <= 0;
                end
            end else begin
                read_age <= 0;
                if (read_previous && tx_index != reserved_words) protocol_error <= 1;
            end
            if (!cs_n && (!wr_n || !rd_n || !eop_n) &&
                !(write_active || read_active || empty_active))
                protocol_error <= 1;
        end
    end
endmodule
`default_nettype wire
