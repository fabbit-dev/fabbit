`timescale 1ns/1ps
`default_nettype none

module tb_scope_record_commit;
  localparam int GuardTicks = 12;
  logic clk25 = 0;
  always #20 clk25 = !clk25;
  logic rst = 1, permit = 0, start_epoch = 0, submit = 0, take = 0;
  logic record_bank = 1;
  logic [31:0] new_epoch = 0, record_epoch = 0;
  logic [31:0] record_sequence = 0;
  wire epoch_accepted, record_ready, commit, discard, bank;

  wire flush = 1'b0;
  scope_record_commit #(.GuardTicks(GuardTicks)) dut (.*);

  task automatic epoch(input [31:0] token, input bit accepted);
    new_epoch = token;
    start_epoch = 1;
    #1;
    if (epoch_accepted !== accepted) $fatal(1, "epoch %h eligibility", token);
    @(negedge clk25);
    start_epoch = 0;
  endtask

  task automatic enqueue(input [31:0] token);
    record_epoch = token;
    record_sequence = record_sequence + 1;
    submit = 1;
    #1;
    if (!record_ready) $fatal(1, "record was not admitted");
    @(negedge clk25);
    submit = 0;
    #1;
    if (bank !== record_bank || commit || record_ready) $fatal(1, "bad admission");
  endtask

  task automatic wait_guard;
    repeat (GuardTicks - 1) begin
      @(negedge clk25);
      #1;
      if (commit) $fatal(1, "record committed too early");
    end
    @(negedge clk25);
  endtask

  initial begin
    repeat (2) @(negedge clk25);
    rst = 0;
    permit = 1;
    take = 1;
    epoch(32'hffff_fffe, 1);
    enqueue(32'hffff_fffe);
    wait_guard();
    #1;
    if (!commit || discard) $fatal(1, "record failed to commit");
    @(negedge clk25);
    #1;
    if (commit || record_ready) $fatal(1, "duplicate record not rejected");

    enqueue(32'hffff_fffe);
    wait_guard();
    permit = 0;
    #1;
    if (commit || !discard) $fatal(1, "same-cycle fault did not preempt");
    @(negedge clk25);
    permit = 1;
    epoch(32'hffff_fffe, 0);
    #1;
    if (record_ready || commit || discard) $fatal(1, "stale epoch recovered");

    epoch(32'hffff_ffff, 1);
    record_bank = 0;
    enqueue(32'hffff_ffff);
    new_epoch = 0;
    start_epoch = 1;
    #1;
    if (!epoch_accepted || !discard || commit) $fatal(1, "old bank survived epoch wrap");
    @(negedge clk25);
    start_epoch = 0;
    epoch(32'hffff_ffff, 0);
    epoch(32'h8000_0000, 0);
    #1;
    if (record_ready) $fatal(1, "old record valid in new epoch");

    take = 0;
    enqueue(0);
    repeat (GuardTicks + 2) @(negedge clk25);
    if (commit || discard) $fatal(1, "interfered with backpressure");
    permit = 0;
    take = 1;
    #1;
    if (!discard || commit || bank) $fatal(1, "held bank leaked after fault");
    $display("PASS Scope record commit: holdoff, simultaneous fault, epoch wrap and backpressure");
    $finish;
  end
  initial begin
    #10000;
    $fatal(1, "simulation timed out");
  end
endmodule
