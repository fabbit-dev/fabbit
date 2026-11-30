`default_nettype none

// Dedicated Rev. A audio image. The supervisor owns UHSIF DATA and strobes.
module kelvin_rev_a_audio (
    input wire clk, pclk, cs_n, wr_n, rd_n, oe_n, eop_n,
    input wire [1:0] sel,
    input wire [15:0] data,
    output wire rdne, wrnf, fpga_ready,
    output wire kelvin_i2s_bclk, kelvin_i2s_lrclk, kelvin_i2s_din
);
    wire feedback, feedback_global, audio_unbuffered, audio_clk, locked;
    wire pclk_global, pclk_reset, audio_reset;
    // 25 MHz * 29 / 59 = 12.288136 MHz. The 725 MHz VCO uses integer dividers.
    MMCME2_BASE #(
        .CLKIN1_PERIOD(40.0), .DIVCLK_DIVIDE(1),
        .CLKFBOUT_MULT_F(29.0), .CLKOUT0_DIVIDE_F(59.0)
    ) audio_mmcm (
        .CLKIN1(clk), .CLKFBIN(feedback_global), .CLKFBOUT(feedback),
        .CLKOUT0(audio_unbuffered), .LOCKED(locked), .PWRDWN(1'b0), .RST(1'b0)
    );
    BUFG audio_feedback (.I(feedback), .O(feedback_global));
    BUFG audio_clock_buffer (.I(audio_unbuffered), .O(audio_clk));
    BUFG pclk_buffer (.I(pclk), .O(pclk_global));
    reset_sync audio_reset_sync (.clk(audio_clk), .rst_in(!locked), .rst_out(audio_reset));
    reset_sync pclk_reset_sync (.clk(pclk_global), .rst_in(!locked), .rst_out(pclk_reset));
    // The host must observe readiness before it starts pulsing PCLK.
    assign fpga_ready = !audio_reset;

    kelvin_audio_endpoint sound (
        .pclk(pclk_global), .pclk_reset(pclk_reset), .audio_clk(audio_clk), .audio_reset(audio_reset),
        .cs_n(cs_n), .wr_n(wr_n), .rd_n(rd_n), .oe_n(oe_n), .eop_n(eop_n), .sel(sel),
        .data(data), .rdne(rdne), .wrnf(wrnf),
        .kelvin_i2s_bclk(kelvin_i2s_bclk), .kelvin_i2s_lrclk(kelvin_i2s_lrclk),
        .kelvin_i2s_din(kelvin_i2s_din)
    );
endmodule

`default_nettype wire
