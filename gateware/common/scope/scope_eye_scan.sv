`default_nettype none

// Firmware holds each training pattern (Sync then Custom) until acknowledged.
// Acquisition stays gated until both scans and the normal-frame drain finish.
module scope_eye_scan #(
    parameter int EyeWords = 64,
    parameter int SettleWords = 8,
    parameter int NormalWords = 32,
    parameter int TimeoutTicks = 25000,
    localparam int CountWords = SettleWords + ((EyeWords > NormalWords) ? EyeWords : NormalWords),
    localparam int WordWidth = $clog2(CountWords + 1),
    localparam int TimeoutWidth = $clog2(TimeoutTicks + 1)
) (
    input wire clk25, reset, fault25,
    input wire request, input wire [1:0] phase,
    output wire ready,
    output logic done,
    output wire failed, trained25,
    input wire calibrated25, tap_ready, tap_applied,
    output wire tap_request,
    output logic [4:0] tap_value,
    input wire clk_word, rst_word, frame_progress,
    input wire [63:0] frame_data,
    output wire sync_pattern_ok
);
  localparam logic [1:0] Sync = 2'd0, Custom = 2'd1, Normal = 2'd2;
  typedef enum logic [3:0] {Idle, LoadTap, WaitTap, ArmMeasure, Measure, Choose,
                            Acknowledge, Trained, Failed} state_t;
  state_t state = Idle;
  logic [1:0] next_phase = Sync;
  logic prev_request = 1'b1, calibrate_seen = 1'b0, recheck = 1'b0;
  logic [TimeoutWidth-1:0] age;
  logic [31:0] pass_map;
  logic [5:0] cursor, run_len, best_len;
  logic [4:0] best_center;
  logic measure_active25, custom_select25, normal_select25;
  wire fresh = request && !prev_request;
  wire reset_ctl;
  wire pass25, reject25;
  wire have_result = pass25 || reject25;
  reset_sync ctl_reset_sync (.clk(clk25), .rst_in(reset), .rst_out(reset_ctl));

  assign ready = !reset_ctl && !fault25 && calibrated25 && state == Idle && !prev_request && !have_result;
  assign failed = !reset_ctl && (state == Failed || fault25 || (calibrate_seen && !calibrated25));
  assign trained25 = !reset_ctl && calibrated25 && !failed && state == Trained;
  assign tap_request = !reset_ctl && !failed && state == LoadTap && tap_ready && !have_result;

  // Mode is stable before the start level crosses and until the result is
  // returned. For Normal there is no tap reload, so stale results also have
  // to clear before the next measurement can be armed.
  wire measure_word, check_custom_word, check_normal_word;
  logic pass_word, reject_word;
  assign sync_pattern_ok = !rst_word && measure_word && pass_word &&
                           !check_custom_word && !check_normal_word;
  sync_bit start_cdc (.clk(clk_word), .d(measure_active25), .q(measure_word));
  sync_bit custom_cdc (.clk(clk_word), .d(custom_select25), .q(check_custom_word));
  sync_bit normal_cdc (.clk(clk_word), .d(normal_select25), .q(check_normal_word));
  sync_bit pass_cdc (.clk(clk25), .d(pass_word), .q(pass25));
  sync_bit reject_cdc (.clk(clk25), .d(reject_word), .q(reject25));

  logic [WordWidth-1:0] words;
  logic bad;
  wire word_matches = frame_progress && (check_normal_word ||
      frame_data == (check_custom_word ? {8{8'hf4}} : {8{8'h0b}}));
  wire [WordWidth-1:0] measure_last = check_normal_word ?
      WordWidth'(SettleWords + NormalWords - 1) : WordWidth'(SettleWords + EyeWords - 1);
  always_ff @(posedge clk_word) begin
    if (rst_word || !measure_word) begin
      words <= '0;
      bad <= 1'b0;
      pass_word <= 1'b0;
      reject_word <= 1'b0;
    end else if (!pass_word && !reject_word) begin
      words <= words + 1'b1;
      if (words >= WordWidth'(SettleWords) && !word_matches)
        bad <= 1'b1;
      if (words == measure_last) begin
        pass_word <= !bad && word_matches;
        reject_word <= bad || !word_matches;
      end
    end
  end

  wire [5:0] increased_len = pass_map[cursor[4:0]] ? run_len + 1'b1 : 6'd0;
  wire new_longest = increased_len > best_len;
  wire [5:0] completed_length = new_longest ? increased_len : best_len;
  wire [4:0] completed_center = new_longest ?
      cursor[4:0] - 5'(increased_len >> 1) : best_center;

  always_ff @(posedge clk25) begin
    done <= 1'b0;
    prev_request <= request;
    if (reset_ctl) begin
      state <= Idle;
      next_phase <= Sync;
      prev_request <= 1'b1;
      calibrate_seen <= 1'b0;
      recheck <= 1'b0;
      age <= '0;
      tap_value <= '0;
      pass_map <= '0;
      cursor <= '0;
      run_len <= '0;
      best_len <= '0;
      best_center <= '0;
      measure_active25 <= 1'b0;
      custom_select25 <= 1'b0;
      normal_select25 <= 1'b0;
    end else begin
      if (calibrated25)
        calibrate_seen <= 1'b1;
      if (fault25 || (calibrate_seen && !calibrated25) ||
          (fresh && (!ready || phase != next_phase)) ||
          (state != Idle && state != Trained && age == TimeoutWidth'(TimeoutTicks - 1))) begin
        state <= Failed;
        measure_active25 <= 1'b0;
      end else begin
        if (state != Idle && state != Trained && state != Failed)
          age <= age + 1'b1;
        case (state)
          Idle: if (fresh) begin
            age <= '0;
            tap_value <= '0;
            recheck <= 1'b0;
            custom_select25 <= next_phase == Custom;
            normal_select25 <= next_phase == Normal;
            if (next_phase == Normal) state <= ArmMeasure;
            else state <= LoadTap;
          end
          LoadTap: if (tap_ready && !have_result) state <= WaitTap;
          WaitTap: if (tap_applied && !have_result) state <= ArmMeasure;
          ArmMeasure: begin
            measure_active25 <= 1'b1;
            state <= Measure;
          end
          Measure: if (have_result) begin
            measure_active25 <= 1'b0;
            if (next_phase == Normal || recheck) begin
              if (pass25 && !reject25) state <= Acknowledge;
              else state <= Failed;
            end else begin
              pass_map[tap_value] <= pass25 && !reject25 &&
                  (next_phase == Sync || pass_map[tap_value]);
              if (tap_value != 5'd31) begin
                tap_value <= tap_value + 1'b1;
                state <= LoadTap;
              end else if (next_phase == Sync) begin
                state <= Acknowledge;
              end else begin
                cursor <= '0;
                run_len <= '0;
                best_len <= '0;
                best_center <= '0;
                state <= Choose;
              end
            end
          end
          Choose: begin
            run_len <= increased_len;
            best_len <= completed_length;
            best_center <= completed_center;
            if (cursor == 6'd31) begin
              if (completed_length >= 6'd5) begin
                tap_value <= completed_center;
                recheck <= 1'b1;
                state <= LoadTap;
              end else state <= Failed;
            end else cursor <= cursor + 1'b1;
          end
          // Acknowledgment permits the firmware to change ADC words immediately.
          Acknowledge: if (!have_result) begin
            done <= 1'b1;
            next_phase <= next_phase + 1'b1;
            if (next_phase == Normal) state <= Trained;
            else state <= Idle;
          end
          default: begin end
        endcase
      end
    end
  end
endmodule
