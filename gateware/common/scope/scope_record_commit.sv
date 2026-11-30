`default_nettype none

// Commit a completed capture, with its SRAM bank frozen by the producer until
// commit or discard. All inputs and transactions use clk25. This interface
// admits whole records; individual 93.75 MHz words stay in acquisition SRAM.
module scope_record_commit #(
    parameter int GuardTicks = 12
) (
    input  wire        clk25,
    input  wire        rst,
    input  wire        flush,
    input  wire        permit,
    input  wire        start_epoch,
    input  wire [31:0] new_epoch,
    output wire        epoch_accepted,

    input  wire        submit,
    input  wire [31:0] record_epoch,
    input  wire [31:0] record_sequence,
    input  wire        record_bank,
    output wire        record_ready,

    input  wire        take,
    output wire        commit,
    output wire        discard,
    output logic       bank
);
  localparam int CountBits = GuardTicks > 0 ? $clog2(GuardTicks + 1) : 1;
  localparam logic [CountBits-1:0] Guard = CountBits'(GuardTicks);

  logic have_epoch, epoch_live, pending, have_sequence;
  logic [31:0] epoch;
  logic [31:0] last_sequence;
  logic [CountBits-1:0] remaining;
  wire [31:0] advance = new_epoch - epoch;
  wire epoch_is_new = !have_epoch || (advance != 0 && !advance[31]);
  wire [31:0] sequence_advance = record_sequence - last_sequence;
  wire sequence_is_new = !have_sequence || (sequence_advance != 0 && !sequence_advance[31]);
  assign epoch_accepted = !rst && !flush && permit && start_epoch && epoch_is_new;

  assign record_ready = !rst && !flush && permit && epoch_live && !pending
                     && !epoch_accepted && record_epoch == epoch && sequence_is_new;
  assign discard = !rst && pending && (flush || !permit || epoch_accepted);
  assign commit = !rst && pending && !discard && remaining == 0 && take;

  always_ff @(posedge clk25) begin
    if (rst) begin
      have_epoch <= 1'b0;
      epoch_live <= 1'b0;
      epoch <= '0;
      have_sequence <= 1'b0;
      last_sequence <= '0;
      pending <= 1'b0;
      remaining <= '0;
      bank <= 1'b0;
    end else if (flush) begin
      // The word-side reset revokes the record without forgetting the last
      // accepted epoch in the still-running controller domain.
      epoch_live <= 1'b0;
      pending <= 1'b0;
      remaining <= '0;
    end else begin
      if (!permit)
        epoch_live <= 1'b0;
      else if (epoch_accepted) begin
        have_epoch <= 1'b1;
        epoch_live <= 1'b1;
        epoch <= new_epoch;
        have_sequence <= 1'b0;
      end

      if (discard || commit)
        pending <= 1'b0;
      else if (record_ready && submit) begin
        pending <= 1'b1;
        have_sequence <= 1'b1;
        last_sequence <= record_sequence;
        remaining <= Guard;
        bank <= record_bank;
      end else if (pending && remaining != 0)
        remaining <= remaining - 1'b1;
    end
  end
endmodule
