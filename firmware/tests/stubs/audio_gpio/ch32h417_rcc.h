#pragma once
enum { RCC_HB2Periph_GPIOA=4, RCC_HB2Periph_GPIOB=8, RCC_HB2Periph_GPIOC=16,
       RCC_HB2Periph_GPIOD=32, RCC_HB2Periph_GPIOE=64, RCC_HB2Periph_GPIOF=128, ENABLE=1 };
void RCC_HB2PeriphClockCmd(unsigned, int);
