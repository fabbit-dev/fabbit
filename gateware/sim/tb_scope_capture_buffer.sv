`timescale 1ns/1ps
`default_nettype none

module tb_scope_capture_buffer;
  logic clk_word = 0, clk25 = 0;
  logic run_word = 1;
  always #5.333 if (run_word) clk_word = !clk_word;
  always #20 clk25 = !clk25;
  logic rst_word = 1, rst25 = 1, begin_capture = 0, frame_valid = 0;
  wire shared_reset_request = 1'b0;
  logic [31:0] capture_epoch = 7, capture_sequence = 0;
  logic [63:0] frame_data = 0;
  logic permit = 1, start_epoch = 0, release_record = 0, read_word = 0;
  logic [31:0] new_epoch = 7;
  logic [2:0] read_address = 0;
  wire capture_busy, epoch_accepted, record_available, read_valid;
  wire [63:0] read_data;

  scope_capture_buffer #(.Depth(8), .GuardTicks(4)) dut (.*);

  task automatic epoch;
    @(negedge clk25);
    start_epoch = 1;
    #1;
    if (!epoch_accepted) $fatal(1, "epoch rejected");
    @(negedge clk25);
    start_epoch = 0;
  endtask

  task automatic acquire(input int words, input logic [63:0] base);
    @(negedge clk_word);
    while (capture_busy) @(negedge clk_word);
    capture_sequence = capture_sequence + 1;
    begin_capture = 1;
    @(negedge clk_word);
    begin_capture = 0;
    for (int i = 0; i < words; i++) begin
      frame_valid = 1;
      frame_data = base + 64'(i);
      @(negedge clk_word);
    end
    frame_valid = 0;
  endtask

  initial begin
    repeat (4) @(negedge clk25);
    rst_word = 0;
    rst25 = 0;
    repeat (10) @(negedge clk25);
    epoch();
    acquire(3, 64'h10);
    repeat (12) @(negedge clk25);
    if (capture_busy || record_available) $fatal(1, "partial capture escaped");

    acquire(9, 64'ha0);
    wait (record_available);
    repeat (10) @(negedge clk_word);
    if (!capture_busy) $fatal(1, "premature reuse");
    for (int i = 0; i < 8; i++) begin
      @(negedge clk25);
      read_word = 1;
      read_address = i[2:0];
      @(posedge clk25);
      #1;
      if (!read_valid || read_data !== 64'ha0 + 64'(i))
        $fatal(1, "corrupt word %0d", i);
    end
    @(negedge clk25);
    read_word = 0;
    release_record = 1;
    @(negedge clk25);
    release_record = 0;
    wait (!capture_busy);

    acquire(8, 64'hb0);
    permit = 0;
    wait (!capture_busy);
    if (record_available) $fatal(1, "bad record published");

    permit = 1;
    capture_epoch = 8;
    new_epoch = 8;
    @(negedge clk_word);
    begin_capture = 1;
    frame_valid = 1;
    frame_data = 64'hc0;
    @(negedge clk_word);
    begin_capture = 0;
    epoch();
    repeat (12) @(negedge clk25);
    frame_valid = 0;
    if (record_available) $fatal(1, "capture began before epoch delivery");

    capture_epoch = 7;
    repeat (2) @(negedge clk_word);
    if (!capture_busy) $fatal(1, "old epoch armed writer");
    capture_epoch = 8;
    acquire(8, 64'hd0);
    wait (record_available);
    @(negedge clk25);
    read_word = 1;
    @(posedge clk25);
    #1;
    if (!read_valid) $fatal(1, "read did not become valid");
    permit = 0;
    #1;
    if (read_valid || record_available) $fatal(1, "fault did not revoke read");
    wait (!capture_busy);

    permit = 1;
    new_epoch = 9;
    capture_epoch = 9;
    epoch();
    acquire(8, 64'he0);
    wait (record_available);
    @(negedge clk_word);
    release_record = 1;
    rst_word = 1;
    repeat (2) @(negedge clk_word);
    rst_word = 0;
    repeat (12) @(negedge clk25);
    start_epoch = 1;
    #1;
    if (epoch_accepted || record_available || read_valid)
      $fatal(1, "word-only reset allowed stale epoch or record");
    @(negedge clk25);
    start_epoch = 0;
    new_epoch = 10;
    capture_epoch = 10;
    epoch();
    acquire(8, 64'hf0);
    repeat (18) @(negedge clk25);
    if (!record_available || read_valid || !capture_busy)
      $fatal(1, "held commands reached the new record");
    release_record = 0;
    read_word = 0;
    @(negedge clk25);
    read_word = 1;
    @(posedge clk25);
    #1;
    if (!read_valid || read_data !== 64'hf7)
      $fatal(1, "fresh read did not return new data");
    @(negedge clk_word);
    run_word = 0;
    @(negedge clk25);
    rst25 = 1;
    @(negedge clk25);
    rst25 = 0;
    repeat (12) @(negedge clk25);
    start_epoch = 1;
    #1;
    if (!capture_busy || epoch_accepted || record_available || read_valid)
      $fatal(1, "reset completed while the writer clock was stopped");
    start_epoch = 0;
    run_word = 1;
    repeat (12) @(negedge clk25);
    new_epoch = 11;
    capture_epoch = 11;
    epoch();
    repeat (12) @(negedge clk25);
    if (capture_busy || record_available || read_valid)
      $fatal(1, "old descriptor survived reset");

    capture_epoch = 11;
    acquire(8, 64'h110);
    wait (record_available);
    @(negedge clk25);
    new_epoch = 12;
    start_epoch = 1;
    release_record = 1;
    @(negedge clk25);
    start_epoch = 0;
    wait (!capture_busy);
    capture_epoch = 12;
    acquire(8, 64'h120);
    wait (record_available);
    repeat (4) @(negedge clk25);
    if (!record_available || read_valid)
      $fatal(1, "held commands survived ordinary epoch change");
    release_record = 0;
    read_word = 0;
    @(negedge clk25);
    read_word = 1;
    release_record = 1;
    @(posedge clk25);
    #1;
    if (read_valid || record_available)
      $fatal(1, "release did not preempt simultaneous read");
    $display("PASS Scope capture buffer: frozen bank, ordered reads, fault and coordinated reset");
    $finish;
  end
  initial begin
    #10000;
    $fatal(1, "simulation timed out");
  end
endmodule
