`timescale 1ns/1ps

// Philips I2S, 48 kHz stereo at a 12.288 MHz input clock.
module kelvin_i2s_tone #(
    parameter integer HEARTBEAT_CYCLES = 122880  // 10 ms at 12.288 MHz, at least 1
) (
    input  logic audio_clk,
    input  logic audio_reset,
    input  logic heartbeat_valid,
    input  logic continuity_closed,
    output logic kelvin_i2s_bclk,
    output logic kelvin_i2s_lrclk,
    output logic kelvin_i2s_din
);
    localparam integer TIMER_BITS = $clog2(HEARTBEAT_CYCLES + 1);
    localparam logic [TIMER_BITS-1:0] HEARTBEAT_RELOAD = TIMER_BITS'(HEARTBEAT_CYCLES);
    localparam logic [15:0] POSITIVE_PCM = 16'sd512;
    localparam logic [15:0] NEGATIVE_PCM = -16'sd512;

    logic heartbeat_seen;
    wire fresh_heartbeat = heartbeat_valid && !heartbeat_seen;
    logic [TIMER_BITS-1:0] remaining;
    logic [1:0] divider;
    logic [5:0] bit_slot;
    logic [4:0] tone_phase;
    logic [15:0] frame_pcm, serial_bits;

    always_ff @(posedge audio_clk) begin
        if (audio_reset) begin
            heartbeat_seen <= 1'b1;
            remaining <= '0;
            divider <= '0;
            // Start with a silent right slot so the first WS edge follows
            // the first BCLK edge by half a bit, within the amp's startup window.
            bit_slot <= 6'd32;
            tone_phase <= '0;
            frame_pcm <= '0;
            serial_bits <= '0;
            kelvin_i2s_bclk <= 1'b0;
            kelvin_i2s_lrclk <= 1'b0;
            kelvin_i2s_din <= 1'b0;
        end else begin
            heartbeat_seen <= heartbeat_valid;
            if (!continuity_closed)
                remaining <= '0;
            else if (fresh_heartbeat)
                remaining <= HEARTBEAT_RELOAD;
            else if (remaining != 0)
                remaining <= remaining - 1'b1;

            divider <= divider + 1'b1;
            if (divider == 1)
                kelvin_i2s_bclk <= 1'b1;

            if (divider == 3) begin
                kelvin_i2s_bclk <= 1'b0;
                bit_slot <= bit_slot + 1'b1;
                kelvin_i2s_lrclk <= bit_slot[5];
                if (bit_slot[4:0] == 0) begin
                    // WS changes one BCLK before the MSB. The bit at its
                    // transition is the final zero pad of the previous slot.
                    kelvin_i2s_din <= 1'b0;
                    if (bit_slot[5]) begin
                        serial_bits <= frame_pcm;
                    end else if (continuity_closed && (fresh_heartbeat || remaining > 1)) begin
                        // Identical L/R, 2 kHz square, -36 dBFS peak.
                        frame_pcm <= tone_phase < 12 ? POSITIVE_PCM : NEGATIVE_PCM;
                        serial_bits <= tone_phase < 12 ? POSITIVE_PCM : NEGATIVE_PCM;
                        tone_phase <= tone_phase == 23 ? 0 : tone_phase + 1'b1;
                    end else begin
                        frame_pcm <= '0;
                        serial_bits <= '0;
                        tone_phase <= '0;
                    end
                end else begin
                    kelvin_i2s_din <= serial_bits[15];
                    serial_bits <= {serial_bits[14:0], 1'b0};
                end
            end
        end
    end
endmodule
