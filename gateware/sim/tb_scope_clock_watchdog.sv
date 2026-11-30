`timescale 1ns/1ps
`default_nettype none

module tb_scope_clock_watchdog;
  logic clk25 = 0, oscillator = 0;
  always #20 clk25 = !clk25;
  always #1.333 oscillator = !oscillator;
  logic run_lclk = 1, parked_level = 0, run_fclk = 1;
  wire lclk = run_lclk ? oscillator : parked_level;
  logic rst25 = 1, rst_lclk = 1, rearm = 0, fault_now = 0;
  logic [1:0] fclk_phase = 0;
  always @(posedge lclk) fclk_phase <= fclk_phase + 1'b1;
  wire frame_edge = run_fclk && fclk_phase == 0;
  wire rearm_ready, permit;
  realtime max_latency = 0;
  logic [1:0] parked_levels = 0;

  scope_clock_watchdog dut (.*);

  task automatic arm;
    @(negedge clk25);
    rearm = 1;
    @(negedge clk25);
    rearm = 0;
  endtask

  task automatic restart_clocks;
    run_lclk = 1;
    run_fclk = 1;
    repeat (12) @(negedge clk25);
    if (permit) $fatal(1, "clock recovery cleared fault");
    arm();
    if (!permit) $fatal(1, "healthy clocks failed rearm");
  endtask

  task automatic check_timeout;
    realtime stopped_at;
    stopped_at = $realtime;
    wait (!permit);
    if ($realtime - stopped_at > max_latency)
      max_latency = $realtime - stopped_at;
    if ($realtime - stopped_at > 400.0)
      $fatal(1, "late watchdog timeout");
    repeat (9) @(negedge clk25);
    arm();
    if (permit) $fatal(1, "rearm accepted with missing clock");
  endtask

  initial begin
    repeat (3) @(negedge clk25);
    rst25 = 0;
    rst_lclk = 0;
    arm();
    if (permit) $fatal(1, "premature rearm");
    restart_clocks();
    for (int phase = 0; phase < 40; phase++) begin
      repeat (16) @(negedge clk25);
      if (!permit) $fatal(1, "false expiry");
      #(phase);
      parked_level = oscillator;
      parked_levels[parked_level] = 1;
      run_lclk = 0;
      check_timeout();
      restart_clocks();
      #(phase);
      run_fclk = 0;
      check_timeout();
      restart_clocks();
    end
    fault_now = 1;
    rearm = 1;
    #1;
    if (permit) $fatal(1, "concurrent fault failed to suppress permit");
    @(negedge clk25);
    fault_now = 0;
    rearm = 0;
    #1;
    if (permit) $fatal(1, "concurrent rearm cleared fault");
    if (parked_levels != 2'b11) $fatal(1, "both stopped levels must be covered");
    $display("PASS Scope watchdog: 80 phase cases, max latency %0.3f ns", max_latency);
    $finish;
  end

  initial begin
    #200000;
    $fatal(1, "simulation timed out");
  end
endmodule
