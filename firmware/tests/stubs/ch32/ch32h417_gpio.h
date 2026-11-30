#pragma once
#include <stdint.h>
typedef struct { uint16_t GPIO_Pin; int GPIO_Mode, GPIO_Speed; } GPIO_InitTypeDef;
enum { GPIOA = 1, GPIOB, GPIOC, GPIOE, GPIOF, GPIO_Pin_3 = 8, GPIO_Pin_4 = 16, GPIO_Pin_5 = 32, GPIO_Pin_7 = 128, GPIO_Pin_9 = 1 << 9, GPIO_Pin_10 = 1 << 10, GPIO_Pin_11 = 1 << 11, GPIO_Pin_15 = 1 << 15,
       GPIO_Mode_Out_PP = 16, GPIO_Speed_Low = 0 };
void GPIO_Init(int, GPIO_InitTypeDef *);
void GPIO_ResetBits(int, uint16_t);
void GPIO_SetBits(int, uint16_t);
uint8_t GPIO_ReadInputDataBit(int, uint16_t);
