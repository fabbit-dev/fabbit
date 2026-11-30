`timescale 1ns/1ps
`default_nettype none

module tb_uhsif_wch_master #(
    parameter real PclkNs = 12.5,
    parameter integer GapCycles = 200,
    parameter integer PacketWords = 1024
);
  logic pclk = 0;
  always #(PclkNs / 2.0) pclk = !pclk;
  logic reset = 1, master_oe = 0;
  logic cs_n = 1, wr_n = 1, rd_n = 1, oe_n = 1, eop_n = 1;
  localparam logic [1:0] READ_LINE = 0, WRITE_LINE = 1;
  logic [1:0] sel = READ_LINE;
  logic reserve_write = 0, reserve_read = 0;
  logic [15:0] master_data, slave_seed, expected_write;
  integer read_words = 0;
  localparam integer CountWidth = $clog2(PacketWords + 1);
  wire rdne, wrnf, slave_oe, rx_valid, rx_empty, protocol_error;
  wire [CountWidth-1:0] written, read_count;
  wire [15:0] rx_word, pad_out;
  logic [15:0] received [0:PacketWords-1];
  integer empty_packets = 0;
  logic expect_protocol_error = 0;
  tri [15:0] data;
  assign data = master_oe ? master_data : 16'hzzzz;
  assign data = slave_oe ? pad_out : 16'hzzzz;
  uhsif_fpga_slave #(.Capacity(PacketWords)) slave (
    .pclk(pclk), .reset(reset), .cs_n(cs_n), .wr_n(wr_n), .rd_n(rd_n), .oe_n(oe_n),
    .eop_n(eop_n), .sel(sel), .pad_in(data), .pad_out(pad_out), .pad_drive(slave_oe),
    .reserve_rx(reserve_write), .reserve_tx(reserve_read), .tx_words(CountWidth'(read_words)),
    .tx_word(slave_seed + 16'(read_count)), .tx_index(read_count), .rx_index(written),
    .rx_word(rx_word), .rx_valid(rx_valid), .rx_empty(rx_empty),
    .rdne(rdne), .wrnf(wrnf), .protocol_error(protocol_error)
  );
  always @(posedge pclk) begin
    if (protocol_error && !expect_protocol_error) $fatal(1, "FPGA protocol_error");
    if (rx_valid) received[written] <= rx_word;
    if (rx_empty) empty_packets <= empty_packets + 1;
  end

  integer cycles = 0, write_verified = 0, read_verified = 0;
  always @(posedge pclk) begin
    cycles <= cycles + 1;
    if (master_oe && slave_oe) $fatal(1, "DATA ownership collision");
    if (cs_n && (master_oe || slave_oe || data !== 16'hzzzz)) $fatal(1, "DATA not Hi-Z in idle");
    if (!reset && !expect_protocol_error && !cs_n && !wr_n) begin
      if (!master_oe || !rd_n || !oe_n || sel != WRITE_LINE || data !== expected_write)
        $fatal(1, "WCH->FPGA DATA mismatch at %0d", write_verified);
      write_verified <= write_verified + 1;
    end
  end

  task automatic idle(input integer clocks);
    repeat (clocks) @(negedge pclk);
  endtask

  task automatic write_packet(input integer words, input logic [15:0] seed, input integer pause_clocks);
    idle(pause_clocks);
    sel = WRITE_LINE;
    reserve_write = 1;
    idle(1);
    reserve_write = 0;
    if (!wrnf) $fatal(1, "WRNF did not offer packet capacity");
    cs_n = 0;
    idle(1);
    if (words == 0) begin
      eop_n = 0;
      idle(1);
      eop_n = 1;
    end else begin
      wr_n = 0;
      master_oe = 1;
      for (integer i = 0; i < words; i++) begin
        expected_write = seed + 16'(i);
        master_data = expected_write;
        idle(1);
      end
      wr_n = 1;
      master_oe = 0;
    end
    cs_n = 1;
    idle(1);
    if (!wrnf) $fatal(1, "WRNF completion changed before two cycles");
    idle(1);
    if (wrnf || written != words) $fatal(1, "WRNF completion or FPGA receive count");
    for (integer j = 0; j < words; j++)
      if (received[j] !== (seed + 16'(j))) $fatal(1, "FPGA receive buffer differs at %0d", j);
    idle(1);
  endtask

  task automatic read_packet(input integer words, input logic [15:0] seed, input integer pause_clocks);
    idle(pause_clocks);
    sel = READ_LINE;
    reserve_read = 1;
    slave_seed = seed;
    read_words = words;
    idle(1);
    reserve_read = 0;
    if (!rdne) $fatal(1, "RDNE did not offer complete packet");
    cs_n = 0;
    oe_n = 0;
    idle(1);
    rd_n = 0;
    repeat (2) begin
      @(posedge pclk);
      if (data !== 16'hzzzz) $fatal(1, "DATA driven during read latency");
      idle(1);
    end
    for (integer i = 0; i < words; i++) begin
      @(posedge pclk);
      if (!slave_oe || data !== (seed + 16'(i))) $fatal(1, "FPGA->WCH DATA mismatch at %0d", i);
      read_verified++;
      idle(1);
    end
    rd_n = 1;
    oe_n = 1;
    cs_n = 1;
    idle(1);
    if (!rdne) $fatal(1, "RDNE completion changed before two cycles");
    idle(1);
    if (rdne || read_count != words) $fatal(1, "RDNE completion or WCH receive count");
    idle(1);
  endtask

  task automatic report_goodput(input string label, input integer words, input integer elapsed);
    real rate;
    rate = 2.0 * words * 1000 / (elapsed * PclkNs);
    $display("GOODPUT %s words=%0d cycles=%0d MBps=%0.3f", label, words, elapsed, rate);
    if (rate < 100.0) $fatal(1, "digital goodput below target in %s", label);
  endtask

  integer begin_cycle;
  initial begin
    idle(4);
    reset = 0;
    idle(1);
    if (wrnf || rdne || data !== 16'hzzzz) $fatal(1, "unexpected flags or drive after reset");
    write_packet(0, 0, 3);
    if (empty_packets != 1) $fatal(1, "zero-length packet not passed");
    write_packet(1, 16'hffff, 3);
    read_packet(1, 16'habcd, 3);
    write_packet(17, 16'hfffa, 3);
    read_packet(17, 16'hfff9, 3);

    begin_cycle = cycles;
    repeat (16) write_packet(PacketWords, 16'(cycles), GapCycles);
    report_goodput("WCH_to_FPGA", 16 * PacketWords, cycles - begin_cycle);
    begin_cycle = cycles;
    repeat (16) read_packet(PacketWords, 16'(cycles), GapCycles);
    report_goodput("FPGA_to_WCH", 16 * PacketWords, cycles - begin_cycle);
    begin_cycle = cycles;
    repeat (16) begin
      write_packet(PacketWords, 16'(cycles), GapCycles);
      read_packet(PacketWords, 16'(cycles), GapCycles);
    end
    report_goodput("alternating_aggregate", 32 * PacketWords, cycles - begin_cycle);
    if (write_verified != 32 * PacketWords + 18 || read_verified != 32 * PacketWords + 18)
      $fatal(1, "scoreboard totals");
    // Deliberately request malformed traffic after collecting timing totals.
    expect_protocol_error = 1;
    reserve_read = 1;
    read_words = 0;
    idle(1);
    reserve_read = 0;
    if (!protocol_error || rdne || slave_oe) $fatal(1, "zero-length TX reservation escaped");
    reset = 1;
    idle(1);
    reset = 0;
    cs_n = 0;
    sel = WRITE_LINE;
    wr_n = 0;
    idle(1);
    if (!protocol_error || rx_valid || slave_oe) $fatal(1, "unreserved host write escaped");
    cs_n = 1;
    wr_n = 1;
    reset = 1;
    idle(1);
    reset = 0;
    expect_protocol_error = 0;
    idle(1);
    if (protocol_error || wrnf || rdne || data !== 16'hzzzz) $fatal(1, "reset did not clear state");
    $display("PASS UHSIF master/slave DATA direction, idle, packets and goodput");
    $finish;
  end

  initial begin
    #10ms;
    $fatal(1, "UHSIF simulation timed out");
  end
endmodule
