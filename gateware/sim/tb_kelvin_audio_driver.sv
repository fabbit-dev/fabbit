`timescale 1ns/1ps
// Exchange GPIO snapshots with the compiled CH32 driver, using the Rev. A pin map.
module tb_kelvin_audio_driver;
    reg pclk=0, reset=1, audio_clk=0;
    always #40.690 audio_clk=~audio_clk;
    reg [15:0] a,b,c,d,e,f;
    wire wrnf, bclk, din;
    wire [15:0] data={a[15:13],c[9:6],f[2:0],d[15:10]};
    kelvin_audio_endpoint dut(.pclk(pclk), .pclk_reset(reset), .audio_clk(audio_clk),
        .audio_reset(reset), .cs_n(b[14]), .wr_n(b[13]), .rd_n(b[11]),
        .oe_n(b[12]), .eop_n(e[13]), .sel(e[9:8]), .data(data),
        .rdne(), .wrnf(wrnf), .kelvin_i2s_bclk(bclk), .kelvin_i2s_lrclk(),
        .kelvin_i2s_din(din));
    integer dt, ones=0, first_us=0, last_us=0;
    realtime origin;
    always @(posedge bclk) if (din) begin
        if (!ones || ($realtime-origin)/1000-last_us > 100)
            first_us=$rtoi(($realtime-origin)/1000);
        last_us=$rtoi(($realtime-origin)/1000);
        ones=ones+1;
    end
    initial begin
        #100; pclk=1; #100; pclk=0; reset=0; origin=$realtime;
        while ($fscanf('h80000000,"%d %h %h %h %h %h %h",dt,a,b,c,d,e,f)==7) begin
            pclk=f[11];
            #(dt*1000);
            $display("%0d %0d %0d %0d",wrnf,ones,first_us,last_us);
            $fflush();
        end
        $finish(0);
    end
endmodule
