# Use the STM32C0 CMSIS Device Include directory and the Arm CMSIS Core Include
# directory. Both may point to the same directory if headers are co-located.
CROSS ?= arm-none-eabi-
CMSIS_DEVICE ?=
CMSIS_CORE ?=
BUILD_DIR ?= build

CFLAGS = -mcpu=cortex-m0plus -mthumb -std=c11 -Os -ffreestanding \
         -fdata-sections -ffunction-sections -Wall -Wextra -Werror
CPPFLAGS = -I$(CMSIS_DEVICE) -I$(CMSIS_CORE)

.PHONY: all
all: $(BUILD_DIR)/sink-admission.bin

$(BUILD_DIR)/sink-admission.elf: main.c sink_policy.c sink_policy.h sink.ld
	@mkdir -p $(BUILD_DIR)
	$(CROSS)gcc $(CPPFLAGS) $(CFLAGS) -Wl,--gc-sections -nostdlib -T sink.ld \
		main.c sink_policy.c -lgcc -o $@

$(BUILD_DIR)/sink-admission.bin: $(BUILD_DIR)/sink-admission.elf
	$(CROSS)objcopy -O binary $< $@
