`timescale 1ns/1ps
module tb_kelvin_i2s_tone;
    logic clk = 0, reset = 1, heartbeat = 0, closed = 0;
    wire bclk, lrclk, data;
    always #40.690 clk = ~clk;

    kelvin_i2s_tone dut (
        .audio_clk(clk), .audio_reset(reset),
        .heartbeat_valid(heartbeat), .continuity_closed(closed),
        .kelvin_i2s_bclk(bclk), .kelvin_i2s_lrclk(lrclk), .kelvin_i2s_din(data)
    );

    integer phase = 0, words = 0, positive_frames = 0, negative_frames = 0;
    logic ws = 0, synced = 0, have_left = 0;
    logic [15:0] shift_word, left_sample, latest_sample = 0;
    realtime last_clock = 0, positive_request = 0, first_pcm_bit = 0;
    realtime last_nonzero = 0;

    always @(posedge bclk or posedge reset) begin
        if (reset) begin
            synced = 0;
            ws = 0;
            have_left = 0;
            last_clock = 0;
        end else begin
            if (last_clock != 0 && ($realtime - last_clock < 325.50 ||
                                    $realtime - last_clock > 325.54))
                $fatal(1, "BCLK period %0.3f ns", $realtime - last_clock);
            last_clock = $realtime;
            if (lrclk != ws) begin
                if ((synced && phase != 31) || data)
                    $fatal(1, "WS spacing or I2S one-bit delay");
                ws = lrclk;
                synced = 1;
                phase = 0;
            end else if (synced) begin
                phase = phase + 1;
                if (phase > 31)
                    $fatal(1, "missing WS edge");
                if (phase <= 16) begin
                    if (data && positive_request != 0 && first_pcm_bit == 0)
                        first_pcm_bit = $realtime;
                    shift_word = {shift_word[14:0], data};
                    if (phase == 16) begin
                        if (shift_word != 16'd0 && shift_word != 16'd512 &&
                            shift_word != -16'sd512)
                            $fatal(1, "wrong PCM code: %h", shift_word);
                        latest_sample = shift_word;
                        words++;
                        if (shift_word != 0)
                            last_nonzero = $realtime;
                        if (!ws) begin
                            left_sample = shift_word;
                            have_left = 1;
                            if (shift_word == 16'd512) positive_frames++;
                            if (shift_word == -16'sd512) negative_frames++;
                        end else if (have_left && shift_word != left_sample) begin
                            $fatal(1, "left/right PCM mismatch");
                        end
                    end
                end else if (data) begin
                    $fatal(1, "nonzero slot padding");
                end
            end
        end
    end

    always @(negedge reset) begin : startup_sequence
        realtime bclk_started;
        @(posedge bclk);
        bclk_started = $realtime;
        @(posedge lrclk);
        if ($realtime - bclk_started > 10417)
            $fatal(1, "LRCLK startup exceeded half its period");
    end

    task automatic send_heartbeat(input logic value);
        @(negedge clk);
        closed = value;
        heartbeat = 1;
        @(negedge clk);
        heartbeat = 0;
    endtask

    initial begin : scenarios
        realtime deadline, first_latency;
        #5000;
        if (bclk || lrclk || data) $fatal(1, "not reset quiet");
        @(negedge clk); reset = 0;
        #100000;
        if (words < 4 || latest_sample) $fatal(1, "not idle quiet");

        positive_request = $realtime;
        send_heartbeat(1);
        #600000;
        first_latency = first_pcm_bit - positive_request;
        if (first_pcm_bit == 0 || first_latency > 22000)
            $fatal(1, "first nonzero PCM bit late: %0.1f ns", first_latency);
        if (positive_frames < 12 || negative_frames < 12)
            $fatal(1, "missing part of 2 kHz signed waveform");

        // Repeated heartbeat renews the lease. A held true state cannot renew it.
        #7400000;
        // Simulate the command adapter wedging its strobe high.
        @(negedge clk); heartbeat = 1;
        #3000000;
        if ($realtime - last_nonzero > 22000)
            $fatal(1, "heartbeat failed to renew lease");
        deadline = $realtime + 7000000;
        #7200000;
        if (latest_sample || last_nonzero > deadline + 22000)
            $fatal(1, "expiry failed");
        #100000;
        if (latest_sample) $fatal(1, "tone restarted from a stuck heartbeat");
        @(negedge clk); heartbeat = 0;

        // Launch just after the left boundary, the longest wait to a new frame.
        @(negedge lrclk);
        positive_request = $realtime;
        first_pcm_bit = 0;

        send_heartbeat(1);
        #100000;
        if (!latest_sample) $fatal(1, "fresh true failed to restart");
        first_latency = first_pcm_bit - positive_request;
        if (first_latency < 22000 || first_latency > 23400)
            $fatal(1, "unexpected worst phase first bit latency: %0.1f ns", first_latency);
        send_heartbeat(0);
        #45000;
        if (latest_sample) $fatal(1, "false command failed to mute");
        @(negedge clk); closed = 1;
        #100000;
        if (latest_sample) $fatal(1, "closed level alone renewed lease");
        send_heartbeat(1);
        #100000;
        if (!latest_sample) $fatal(1, "second restart failed");
        @(negedge clk); reset = 1;
        #200;
        if (bclk || lrclk || data) $fatal(1, "reset pin levels");
        @(negedge clk); reset = 0;
        #100000;
        if (latest_sample) $fatal(1, "prior heartbeat survived reset");
        $display("PASS Kelvin I2S: 48 kHz stereo, 32-bit slots, first nonzero bit %.2f us, expiry, false and reset",
                 first_latency / 1000.0);
        $finish;
    end

    initial begin
        #30000000;
        $fatal(1, "timeout");
    end
endmodule
