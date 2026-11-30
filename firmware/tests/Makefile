OUT := ../../build/firmware-tests
COMP := ../ports/esp32s3/components
CPPFLAGS := -Istubs -I$(COMP)/fpga_link/include -I$(COMP)/nes_rom/include -I$(COMP)/profile_mgr/include \
            -I../components/rom/include -I../ports/esp32s3/main -I$(COMP)/retro_rom/include \
            -I$(COMP)/la_capture/include
CFLAGS := -std=c11 -g -O1 -Wall -Wextra -Werror -Wno-unused-parameter -fsanitize=address,undefined -fno-omit-frame-pointer
HEADERS := $(wildcard stubs/*.h stubs/freertos/*.h stubs/driver/*.h $(COMP)/*/include/*.h \
             ../components/rom/include/*.h ../ports/esp32s3/main/*.h)

test: test-kelvin-audio test-usb-sink-admission $(OUT)/test_loader $(OUT)/test_rom $(OUT)/test_rom_port $(OUT)/test_rom_entries $(OUT)/test_rom_cart $(OUT)/test_retro $(OUT)/test_retro_hotkeys $(OUT)/test_la $(OUT)/test_la_view $(OUT)/test_la_screen $(OUT)/test_launcher $(OUT)/test_la_demo $(OUT)/test_link_exit $(OUT)/test_dmm_selector $(OUT)/test_dmm_bus $(OUT)/test_supervisor_io $(OUT)/test_mezz_power $(OUT)/test_pd_bus $(OUT)/test_bq_input_budget $(OUT)/test_kelvin_continuity $(OUT)/test_kelvin_high_r
	cd $(OUT) && ./test_loader
	$(OUT)/test_rom
	$(OUT)/test_rom_port
	$(OUT)/test_rom_entries
	$(OUT)/test_rom_cart
	$(OUT)/test_retro
	$(OUT)/test_retro_hotkeys
	$(OUT)/test_la
	cd $(OUT) && ./test_la_view
	$(OUT)/test_la_screen
	cd $(OUT) && ./test_launcher
	$(OUT)/test_la_demo
	$(OUT)/test_link_exit
	$(OUT)/test_dmm_selector
	$(OUT)/test_dmm_bus
	$(OUT)/test_supervisor_io
	$(OUT)/test_mezz_power
	$(OUT)/test_pd_bus
	$(OUT)/test_bq_input_budget
	$(OUT)/test_kelvin_continuity
	$(OUT)/test_kelvin_high_r

$(OUT)/test_kelvin_high_r: test_kelvin_high_r.c ../components/dmm_selector/kelvin_high_r.c ../components/dmm_selector/dmm_selector.c $(wildcard ../components/dmm_selector/include/*.h) | $(OUT)
	$(CC) $(CFLAGS) -I../components/dmm_selector/include $(filter %.c,$^) -o $@

$(OUT)/test_kelvin_continuity: test_kelvin_continuity.c stubs/kelvin_adc_model.h ../components/dmm_selector/kelvin_continuity.c ../components/dmm_selector/dmm_selector.c $(wildcard ../components/dmm_selector/include/*.h) | $(OUT)
	$(CC) $(CFLAGS) -Istubs -I../components/dmm_selector/include $(filter %.c,$^) -o $@

$(OUT)/test_supervisor_io: test_supervisor_io.c ../ports/ch32h417/supervisor_io.c ../ports/ch32h417/supervisor_io.h $(wildcard stubs/ch32/*.h) | $(OUT)
	$(CC) $(CFLAGS) -Istubs/ch32 -I../ports/ch32h417 $(filter %.c,$^) -o $@

$(OUT)/test_mezz_power: test_mezz_power.c ../ports/ch32h417/mezz_power.c ../ports/ch32h417/mezz_power.h | $(OUT)
	$(CC) $(CFLAGS) -I../ports/ch32h417 $(filter %.c,$^) -o $@

.PHONY: test-mezz-power-evt
test: test-mezz-power-evt
test-mezz-power-evt: $(OUT)/test_mezz_power_evt
	$<

$(OUT)/test_mezz_power_evt: test_mezz_power.c ../ports/ch32h417/mezz_power.c ../ports/ch32h417/mezz_power.h | $(OUT)
	$(CC) $(CFLAGS) -DFABBIT_EXPERIMENTAL_SMA=1 -I../ports/ch32h417 $(filter %.c,$^) -o $@

$(OUT)/test_pd_bus: test_pd_bus.c ../ports/ch32h417/pd_bus.c ../ports/ch32h417/pd_bus.h | $(OUT)
	$(CC) $(CFLAGS) -I../ports/ch32h417 $(filter %.c,$^) -o $@

$(OUT)/test_bq_input_budget: test_bq_input_budget.c ../ports/ch32h417/bq_input_budget.c ../ports/ch32h417/bq_input_budget.h | $(OUT)
	$(CC) $(CFLAGS) -I../ports/ch32h417 $(filter %.c,$^) -o $@

.PHONY: test-scope-adc
test: test-scope-adc
test-scope-adc: $(OUT)/test_scope_adc $(OUT)/test_scope_adc_evt
	$(OUT)/test_scope_adc
	$(OUT)/test_scope_adc_evt

$(OUT)/test_scope_adc: test_scope_adc.c ../ports/ch32h417/scope_adc.c ../ports/ch32h417/scope_adc.h | $(OUT)
	$(CC) $(CFLAGS) -I../ports/ch32h417 $(filter %.c,$^) -o $@

$(OUT)/test_scope_adc_evt: test_scope_adc.c ../ports/ch32h417/scope_adc.c ../ports/ch32h417/scope_adc.h | $(OUT)
	$(CC) $(CFLAGS) -DFABBIT_EXPERIMENTAL_SCOPE_EVT=1 -I../ports/ch32h417 $(filter %.c,$^) -o $@

$(OUT)/test_dmm_selector: test_dmm_selector.c ../components/dmm_selector/dmm_selector.c \
                          ../components/dmm_selector/include/dmm_selector.h | $(OUT)
	$(CC) $(CFLAGS) -I../components/dmm_selector/include $(filter %.c,$^) -o $@

$(OUT)/test_dmm_bus: test_dmm_bus.c ../ports/ch32h417/dmm_bus.c ../ports/ch32h417/dmm_bus.h \
                    ../ports/ch32h417/supervisor_io.c ../ports/ch32h417/supervisor_io.h \
                    ../components/dmm_selector/dmm_selector.c ../components/dmm_selector/include/dmm_selector.h \
                    $(wildcard stubs/ch32/*.h) | $(OUT)
	$(CC) $(CFLAGS) -Istubs/ch32 -I../ports/ch32h417 -I../components/dmm_selector/include $(filter %.c,$^) -o $@

.PHONY: test-kelvin-rail-feedback
test: test-kelvin-rail-feedback
test-kelvin-rail-feedback: $(OUT)/test_kelvin_rail_feedback
	$(OUT)/test_kelvin_rail_feedback

$(OUT)/test_kelvin_rail_feedback: test_kelvin_rail_feedback.c ../ports/ch32h417/kelvin_rail_feedback.c \
                                 ../ports/ch32h417/kelvin_rail_feedback.h | $(OUT)
	$(CC) $(CFLAGS) -I../ports/ch32h417 $(filter %.c,$^) -o $@

$(OUT)/test_link_exit: test_link_exit.c $(COMP)/fpga_link/fpga_link.c $(HEADERS) | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -ffunction-sections -fdata-sections $(filter %.c,$^) -Wl,--gc-sections -o $@

$(OUT)/test_la_demo: test_la_demo.c ../ports/esp32s3/main/la_demo.c $(HEADERS) | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter %.c,$^) -o $@

$(OUT)/test_launcher: test_launcher.c ../components/launcher/lc_app.c \
                       ../components/launcher/lc_view.c ../components/ui/ui.c \
                       $(wildcard ../components/ui/assets/*.c) | $(OUT)
	$(CC) $(CFLAGS) -I../components/ui/include -I../components/launcher/include $^ -o $@

$(OUT)/test_la_screen: test_la_screen.c ../ports/esp32s3/main/la_screen.c \
                        $(COMP)/la_capture/la_capture.c ../components/la_view/la_view.c \
                        ../components/launcher/lc_view.c ../components/ui/ui.c \
                        $(wildcard ../components/ui/assets/*.c) $(HEADERS) | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -I$(COMP)/input/include -I../components/la_view/include \
	  -I../components/ui/include -I../components/launcher/include $(filter %.c,$^) -o $@

$(OUT)/test_la_view: test_la_view.c ../components/la_view/la_view.c ../components/launcher/lc_view.c \
                      ../components/ui/ui.c $(wildcard ../components/ui/assets/*.c) | $(OUT)
	$(CC) $(CFLAGS) -I../components/la_view/include -I../components/ui/include \
	  -I../components/launcher/include $^ -o $@

$(OUT)/cmd_capture.o: ../ports/esp32s3/main/cmd_capture.c $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Dmalloc=test_capture_malloc -c $< -o $@

$(OUT)/test_la: test_la.c $(COMP)/la_capture/la_capture.c $(OUT)/cmd_capture.o $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter %.c %.o,$^) -o $@

$(OUT):
	mkdir -p $@

$(OUT)/test_rom: test_rom.c ../components/rom/rom.c $(HEADERS) Makefile | $(OUT)
	$(CC) $(CFLAGS) -I../components/rom/include $(filter %.c,$^) -o $@

$(OUT)/test_rom_cart: test_rom_cart.c ../components/rom/rom_cart.c $(HEADERS) Makefile | $(OUT)
	$(CC) $(CFLAGS) -I../components/rom/include $(filter %.c,$^) -o $@

ROM_SRC := ../components/rom/rom.c ../components/rom/rom_cart.c ../components/rom/rom_file.c

$(OUT)/test_rom_port: test_rom_port.c ../ports/esp32s3/main/rom_port.c $(ROM_SRC) $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter %.c,$^) -o $@

$(OUT)/test_rom_entries: test_rom_entries.c ../ports/esp32s3/main/launcher_port.c ../ports/esp32s3/main/cmd_profile.c ../ports/esp32s3/main/rom_port.c $(COMP)/retro_rom/retro_rom.c $(ROM_SRC) $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) -I$(COMP)/input/include -I../components/launcher/include -I../components/ui/include \
		$(CFLAGS) -Wno-unused-function -ffunction-sections -fdata-sections \
		test_rom_entries.c $(ROM_SRC) -Wl,--gc-sections -o $@

$(OUT)/test_retro: test_retro.c $(COMP)/retro_rom/retro_rom.c $(ROM_SRC) $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) test_retro.c $(ROM_SRC) -o $@

$(OUT)/test_retro_hotkeys: test_retro_hotkeys.c ../ports/esp32s3/main/cmd_pad.c $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -I$(COMP)/input/include -I$(COMP)/pad/include \
	  -Wno-unused-function -ffunction-sections -fdata-sections test_retro_hotkeys.c \
	  -Wl,--gc-sections -o $@

$(OUT)/nes_rom.o: $(COMP)/nes_rom/nes_rom.c $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

$(OUT)/profile_mgr.o: $(COMP)/profile_mgr/profile_mgr.c $(HEADERS) Makefile | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Dfopen=test_fopen -c $< -o $@

$(OUT)/test_loader: test_loader.c $(OUT)/nes_rom.o $(OUT)/profile_mgr.o ../components/rom/rom.c
	$(CC) $(CPPFLAGS) $(CFLAGS) $^ -o $@

.PHONY: test

SINK := ../ports/stm32c011
.PHONY: test-usb-sink-admission
test-usb-sink-admission: $(OUT)/test_usb_sink_admission
	$<

$(OUT)/test_usb_sink_admission: test_usb_sink_admission.c $(SINK)/sink_policy.c $(SINK)/sink_policy.h | $(OUT)
	$(CC) $(CFLAGS) $(filter %.c,$^) -o $@

KELVIN_GATE := ../../gateware
$(OUT)/test_kelvin_audio_link: test_kelvin_audio_link.c ../ports/ch32h417/kelvin_audio.c ../ports/ch32h417/supervisor_io.c ../ports/ch32h417/supervisor_io.h ../components/dmm_selector/kelvin_continuity.c ../components/dmm_selector/dmm_selector.c ../ports/ch32h417/kelvin_audio.h stubs/kelvin_adc_model.h $(wildcard stubs/audio_gpio/*.h ../components/dmm_selector/include/*.h) | $(OUT)
	$(CC) $(CFLAGS) -Istubs -Istubs/audio_gpio -I../ports/ch32h417 -I../components/dmm_selector/include $(filter %.c,$^) -o $@

$(OUT)/kelvin_audio_rtl: $(KELVIN_GATE)/sim/tb_kelvin_audio_driver.sv $(KELVIN_GATE)/common/audio/kelvin_audio_endpoint.sv $(KELVIN_GATE)/common/audio/kelvin_i2s_tone.sv $(KELVIN_GATE)/common/uhsif_fpga_slave.sv $(KELVIN_GATE)/common/cdc/sync_bit.sv | $(OUT)
	iverilog -g2012 -s tb_kelvin_audio_driver -o $@ $^

.PHONY: test-kelvin-audio
test-kelvin-audio: $(OUT)/test_kelvin_audio_link $(OUT)/kelvin_audio_rtl
	python3 run_kelvin_audio_link.py $^
