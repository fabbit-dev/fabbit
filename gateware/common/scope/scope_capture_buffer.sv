`default_nettype none

// One complete capture per lease. Either reset flushes both mailbox endpoints.
// Ordinary acquisition faults use frame_valid and permit without resetting the lease.
module scope_capture_buffer #(
    parameter int Depth = 1024,
    parameter int GuardTicks = 12,
    parameter bit SharedReset = 1'b0,
    localparam int Aw = $clog2(Depth)
) (
    input wire clk_word, rst_word, shared_reset_request,
    input wire begin_capture,
    input wire [31:0] capture_epoch, capture_sequence,
    input wire frame_valid,
    input wire [63:0] frame_data,
    output wire capture_busy,

    input wire clk25, rst25, permit,
    input wire start_epoch,
    input wire [31:0] new_epoch,
    output wire epoch_accepted,
    output wire record_available,
    input wire release_record,
    input wire read_word,
    input wire [Aw-1:0] read_address,
    output wire read_valid,
    output wire [63:0] read_data
);
  wire word_reset, reader_reset, word_released25, reader_released_word;
  wire reset_both = SharedReset ? shared_reset_request : (rst_word || rst25);
  if (SharedReset) begin : g_shared_reset
    // Reuse the calibrated receiver's synchronized reset in this domain.
    assign word_reset = rst_word;
  end else begin : g_local_reset
    reset_sync word_reset_cdc (.clk(clk_word), .rst_in(reset_both), .rst_out(word_reset));
  end
  reset_sync reader_reset_cdc (.clk(clk25), .rst_in(reset_both), .rst_out(reader_reset));
  sync_bit word_released_cdc (.clk(clk25), .d(!word_reset), .q(word_released25));
  sync_bit reader_released_cdc (.clk(clk_word), .d(!reader_reset), .q(reader_released_word));
  wire write_reset = word_reset || !reader_released_word;
  wire read_reset = reader_reset || !word_released25;
  localparam logic [Aw-1:0] LastAddress = Aw'(Depth - 1);
  logic collecting;
  logic [Aw-1:0] address;
  logic [63:0] metadata;
  wire mailbox_busy, epoch_busy, epoch_valid;
  wire [31:0] received_epoch;
  logic word_epoch_valid;
  logic [31:0] word_epoch;
  wire epoch_matches = word_epoch_valid && !epoch_valid && capture_epoch == word_epoch;
  wire write_word = !write_reset && !epoch_valid && collecting && frame_valid;
  wire finished = write_word && address == LastAddress;
  assign capture_busy = write_reset || collecting || mailbox_busy || !epoch_matches;

  retro_mailbox #(.Width(32)) epoch_to_writer (
      .sclk(clk25), .srst(read_reset), .send(epoch_accepted), .data(new_epoch),
      .busy(epoch_busy), .dclk(clk_word), .drst(write_reset),
      .valid(epoch_valid), .received(received_epoch), .complete(epoch_valid)
  );

  always_ff @(posedge clk_word) begin
    if (write_reset) begin
      collecting <= 1'b0;
      address <= '0;
      metadata <= '0;
      word_epoch_valid <= 1'b0;
      word_epoch <= '0;
    end else if (collecting) begin
      if (!frame_valid || epoch_valid || finished)
        collecting <= 1'b0;
      else
        address <= address + 1'b1;
    end else if (begin_capture && !capture_busy) begin
      collecting <= 1'b1;
      address <= '0;
      metadata <= {capture_epoch, capture_sequence};
    end
    if (!write_reset && epoch_valid) begin
      word_epoch_valid <= 1'b1;
      word_epoch <= received_epoch;
    end
  end

  wire descriptor_valid, record_ready, commit, discard;
  wire [63:0] descriptor;
  logic submitted, readable, read_pending;
  logic read_held, release_held;
  wire reject = descriptor_valid && !submitted && !record_ready;
  wire revoke = !permit || epoch_accepted;
  assign record_available = !read_reset && readable && !revoke;
  // A command already asserted before publication belongs to no readable
  // record. Require it to go low before it can affect this lease.
  wire release_now = release_record && !release_held;
  wire complete = reject || discard || (readable && (release_now || revoke));
  wire read_enable = record_available && read_word && !read_held && !release_now;
  assign read_valid = record_available && read_pending && !release_now;

  retro_mailbox #(.Width(64)) lease (
      .sclk(clk_word), .srst(write_reset), .send(finished), .data(metadata),
      .busy(mailbox_busy), .dclk(clk25), .drst(read_reset),
      .valid(descriptor_valid), .received(descriptor), .complete(complete)
  );

  scope_record_commit #(.GuardTicks(GuardTicks)) publish (
      .clk25(clk25), .rst(rst25), .flush(read_reset), .permit(permit),
      .start_epoch(start_epoch && !epoch_busy), .new_epoch(new_epoch), .epoch_accepted(epoch_accepted),
      .submit(descriptor_valid && !submitted), .record_epoch(descriptor[63:32]),
      .record_sequence(descriptor[31:0]), .record_bank(1'b0), .record_ready(record_ready),
      .take(1'b1), .commit(commit), .discard(discard), .bank()
  );

  always_ff @(posedge clk25) begin
    read_pending <= read_enable;
    if (read_reset || complete) begin
      submitted <= 1'b0;
      readable <= 1'b0;
    end else begin
      if (descriptor_valid && record_ready)
        submitted <= 1'b1;
      if (commit)
        readable <= 1'b1;
    end
  end

  always_ff @(posedge clk25) begin
    if (read_reset) begin
      read_held <= 1'b1;
      release_held <= 1'b1;
    end else begin
      if (!record_available || !read_word)
        read_held <= read_word;
      if (!record_available || !release_record)
        release_held <= release_record;
    end
  end

  ram_sdp #(.Width(64), .Depth(Depth)) samples (
      .wclk(clk_word), .we(write_word), .waddr(address), .wdata(frame_data),
      .rclk(clk25), .re(read_enable),
      .raddr(read_address), .rdata(read_data)
  );
endmodule
