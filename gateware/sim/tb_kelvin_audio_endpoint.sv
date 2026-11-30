`timescale 1ns/1ps
`default_nettype none

module tb_kelvin_audio_endpoint;
    localparam integer WatchdogCycles = 49152;
    logic audio_clk = 0, audio_reset = 1;
    always #40.690 audio_clk = !audio_clk;
    logic pclk = 0, pclk_reset = 1;
    logic cs_n = 1, wr_n = 1, rd_n = 1, oe_n = 1, eop_n = 1;
    logic [1:0] sel = 1;
    logic [15:0] data = 0;
    wire rdne, wrnf, bclk, lrclk, din;
    kelvin_audio_endpoint dut (
        .pclk(pclk), .pclk_reset(pclk_reset), .audio_clk(audio_clk), .audio_reset(audio_reset),
        .cs_n(cs_n), .wr_n(wr_n), .rd_n(rd_n), .oe_n(oe_n), .eop_n(eop_n),
        .sel(sel), .data(data), .rdne(rdne), .wrnf(wrnf),
        .kelvin_i2s_bclk(bclk), .kelvin_i2s_lrclk(lrclk), .kelvin_i2s_din(din)
    );

    integer nonzero_samples = 0;
    always @(posedge bclk)
        if (din) nonzero_samples++;

    task automatic pulse_pclk;
        #1000 pclk = 1;
        #1000 pclk = 0;
        if (rdne !== 1'b0) $fatal(1, "write-only endpoint asserted RDNE");
    endtask

    task automatic wait_ready;
        for (integer cycle = 0; cycle < 12; cycle++) begin
            if (wrnf === 1'b1) return;
            pulse_pclk();
        end
        $fatal(1, "WRNF did not recover");
    endtask

    task automatic begin_write(input logic [15:0] word);
        wait_ready();
        data = word;
        cs_n = 0;
        wr_n = 0;
        pulse_pclk();
    endtask

    task automatic end_write;
        cs_n = 1;
        wr_n = 1;
        pulse_pclk();
        if (!wrnf) $fatal(1, "WRNF cleared early");
        pulse_pclk();
        if (wrnf) $fatal(1, "WRNF did not close");
        wait_ready();
    endtask

    task automatic expect_silence;
        integer prev;
        // Finish the current stereo frame before testing idle audio.
        repeat (256) @(negedge audio_clk);
        prev = nonzero_samples;
        repeat (300) @(negedge audio_clk);
        if (nonzero_samples != prev) $fatal(1, "unexpected nonzero PCM");
    endtask

    task automatic expect_tone;
        integer prev;
        prev = nonzero_samples;
        repeat (300) @(negedge audio_clk);
        if (nonzero_samples == prev) $fatal(1, "expected nonzero PCM");
    endtask

    initial begin
        pulse_pclk();
        pclk_reset = 0;
        audio_reset = 0;
        expect_silence();
        begin_write(16'h4b01);
        // Unretired data alone must never be audible.
        expect_silence();
        end_write();
        expect_tone();
        // Refresh between 2 and 4 ms, then stop PCLK completely.
        repeat (30000) @(negedge audio_clk);
        begin_write(16'h4b01);
        end_write();
        repeat (30000) @(negedge audio_clk);
        expect_tone();
        // Audio must time out even though its last command is still closed.
        repeat (WatchdogCycles - 30000) @(negedge audio_clk);
        expect_silence();

        begin_write(16'h4b01);
        end_write();
        expect_tone();
        begin_write(16'h4b00);
        end_write();
        expect_silence();

        // Unknown, empty and malformed packets cannot enable audio.
        begin_write(16'h4b02);
        end_write();
        expect_silence();
        wait_ready();
        cs_n = 0;
        eop_n = 0;
        pulse_pclk();
        cs_n = 1;
        eop_n = 1;
        repeat (2) pulse_pclk();
        wait_ready();
        expect_silence();

        begin_write(16'h4b01);
        end_write();
        expect_tone();
        begin_write(16'h4b01);
        pulse_pclk();
        cs_n = 1;
        wr_n = 1;
        repeat (4) pulse_pclk();
        wait_ready();
        expect_silence();

        // An EOP strobe following a valid-looking word is malformed too.
        begin_write(16'h4b01);
        wr_n = 1;
        eop_n = 0;
        pulse_pclk();
        cs_n = 1;
        eop_n = 1;
        wait_ready();
        expect_silence();

        begin_write(16'h4b01);
        end_write();
        expect_tone();
        pclk_reset = 1;
        audio_reset = 1;
        #1;
        if ({wrnf, bclk, lrclk, din} !== 4'b0000)
            $fatal(1, "reset did not suppress pins with PCLK stopped");
        repeat (4) @(negedge audio_clk);
        audio_reset = 0;
        expect_silence();
        repeat (4) pulse_pclk();
        pclk_reset = 0;
        begin_write(16'h4b01);
        end_write();
        expect_tone();
        $display("PASS: Rev. A audio endpoint, packet framing, CDC, timeout and reset");
        $finish;
    end

    initial begin
        #10000000;
        $fatal(1, "simulation timeout");
    end
endmodule

`default_nettype wire
