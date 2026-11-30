`timescale 1ns/1ps
`default_nettype none
module tb_uhsif_rev_a_selftest #(
    parameter realtime HalfPeriodNs = 6.25
);
    localparam integer Capacity = 1024;
    reg pclk = 0;
    always #(HalfPeriodNs) pclk = !pclk;
    reg cs_n = 1, wr_n = 1, rd_n = 1, oe_n = 1, eop_n = 1;
    reg [1:0] sel = 1;
    reg host_drive = 0;
    reg [15:0] host_word = 0;
    tri [15:0] data;
    assign data = host_drive ? host_word : 16'hzzzz;
    wire rdne, wrnf;
    uhsif_rev_a_selftest dut (.*);

    always @(host_drive or dut.pad_drive)
        if (host_drive && dut.pad_drive) $fatal(1, "WCH and FPGA own DATA together");

    task automatic step;
        @(negedge pclk);
    endtask

    task automatic write_packet(input integer words, input logic [15:0] seed);
        wait (wrnf);
        step();
        sel = 1;
        cs_n = 0;
        step();
        if (words == 0) begin
            eop_n = 0;
            step();
            eop_n = 1;
        end else begin
            host_drive = 1;
            wr_n = 0;
            for (integer i=0; i<words; i++) begin
                host_word = seed + 16'(i * 3);
                step();
            end
            host_drive = 0;
            wr_n = 1;
        end
        cs_n = 1;
        wait (!wrnf);
        step();
        if (data !== 16'hzzzz) $fatal(1, "DATA in idle after write");
    endtask

    task automatic read_packet(input integer words, input logic [15:0] seed);
        wait (rdne);
        step();
        if (wrnf) $fatal(1, "RX capacity announced before TX done");
        sel = 0;
        cs_n = 0;
        oe_n = 0;
        step();
        rd_n = 0;
        repeat (2) begin
            @(posedge pclk);
            if (data !== 16'hzzzz) $fatal(1, "DATA driven during read warmup");
            step();
        end
        for (integer i=0; i<words; i++) begin
            @(posedge pclk);
            if (data !== ((seed + 16'(i * 3)) ^ 16'ha55a))
                $fatal(1, "round trip mismatch at %0d of %0d: %h", i, words, data);
            step();
            if (i == 0 && words > 1) begin
                // Exercise each combinational interlock within a single
                // PCLK cycle, without advancing the synchronous packet.
                oe_n = 1;
                #0.2;
                if (data !== 16'hzzzz) $fatal(1, "OE# must release DATA between PCLK edges");
                oe_n = 0;
                cs_n = 1;
                #0.2;
                if (data !== 16'hzzzz) $fatal(1, "CS# must release DATA between PCLK edges");
                cs_n = 0;
                rd_n = 1;
                #0.2;
                if (data !== 16'hzzzz) $fatal(1, "RD# must release DATA between PCLK edges");
                rd_n = 0;
                wr_n = 0;
                #0.2;
                if (data !== 16'hzzzz) $fatal(1, "WR# must interlock DATA between PCLK edges");
                wr_n = 1;
                eop_n = 0;
                #0.2;
                if (data !== 16'hzzzz) $fatal(1, "EOP# must interlock DATA between PCLK edges");
                eop_n = 1;
                sel = 1;
                #0.2;
                if (data !== 16'hzzzz) $fatal(1, "SEL[0] must interlock DATA between PCLK edges");
                sel = 2;
                #0.2;
                if (data !== 16'hzzzz) $fatal(1, "SEL[1] must interlock DATA between PCLK edges");
                sel = 0;
            end
        end
        if (data !== 16'hzzzz) $fatal(1, "DATA driven past the reserved TX words");
        cs_n = 1;
        rd_n = 1;
        oe_n = 1;
        wait (!rdne);
        step();
        if (data !== 16'hzzzz) $fatal(1, "DATA in idle after read");
    endtask

    initial begin
        realtime write_begin, read_begin;
        real write_rate, read_rate;
        #1;
        if (wrnf !== 1'b0 || rdne !== 1'b0 || data !== 16'hzzzz)
            $fatal(1, "unsafe interface before first PCLK");
        repeat (7) step();
        write_packet(0, 0);
        repeat (6) step();
        if (rdne) $fatal(1, "false response to empty packet");
        write_packet(1, 16'h7041);
        read_packet(1, 16'h7041);
        write_packet(17, 16'hfff9);
        repeat (100) step();
        read_packet(17, 16'hfff9);
        write_begin = $realtime;
        write_packet(Capacity, 16'hbbb0);
        repeat (200) step();
        read_begin = $realtime;
        read_packet(Capacity, 16'hbbb0);
        repeat (200) step();
        write_rate = 2.0 * Capacity * 1000.0 / (read_begin - write_begin);
        read_rate = 2.0 * Capacity * 1000.0 / ($realtime - read_begin);
        if (write_rate < 100.0 || read_rate < 100.0)
            $fatal(1, "2 KiB packet with 200 idle cycles fell below 100 MB/s");
        $display("2 KiB with 200 idle cycles: WCH->FPGA %.3f MB/s, FPGA->WCH %.3f MB/s",
                 write_rate, read_rate);
        write_packet(1, 16'h1250);
        read_packet(1, 16'h1250);
        if (dut.protocol_error) $fatal(1, "Unexpected endpoint protocol error");
        // Inject a conflicting write strobe during an active TX window.
        write_packet(17, 16'h1223);
        wait (rdne);
        step();
        sel = 0;
        cs_n = 0;
        oe_n = 0;
        step();
        rd_n = 0;
        repeat (2) step();
        @(posedge pclk);
        if (data !== (16'h1223 ^ 16'ha55a)) $fatal(1, "Expected active FPGA read");
        step();
        wr_n = 0;
        #0.2;
        if (data !== 16'hzzzz) $fatal(1, "Conflicting strobe must release active DATA");
        repeat (4) begin
            @(posedge pclk);
            if (data !== 16'hzzzz || dut.rx_valid)
                $fatal(1, "Conflicting strobes must never grant bus ownership");
        end
        step();
        cs_n = 1;
        oe_n = 1;
        rd_n = 1;
        wr_n = 1;
        repeat (4) step();
        if (!dut.protocol_error || data !== 16'hzzzz)
            $fatal(1, "Protocol error must stick and DATA remain Hi-Z");
        $display("PASS top-level packets, bus ownership, all Hi-Z interlocks and protocol fault");
        $finish;
    end
    initial begin
        #100000;
        $fatal(1, "UHSIF self-test timed out");
    end
endmodule
