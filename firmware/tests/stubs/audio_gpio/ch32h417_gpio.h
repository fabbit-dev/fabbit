#pragma once
#include <stdint.h>
typedef struct { uint16_t pins, output; } GPIO_TypeDef;
extern GPIO_TypeDef gpio_ports[6];
#define GPIOA (&gpio_ports[0])
#define GPIOB (&gpio_ports[1])
#define GPIOC (&gpio_ports[2])
#define GPIOD (&gpio_ports[3])
#define GPIOE (&gpio_ports[4])
#define GPIOF (&gpio_ports[5])
typedef struct { uint16_t GPIO_Pin; int GPIO_Mode, GPIO_Speed; } GPIO_InitTypeDef;
enum { GPIO_Pin_3 = 8, GPIO_Pin_5 = 32, GPIO_Pin_7 = 128, GPIO_Pin_9 = 1 << 9,
       GPIO_Pin_10 = 1 << 10, GPIO_Pin_11 = 1 << 11, GPIO_Pin_15 = 1 << 15 };
enum { GPIO_Mode_Out_PP, GPIO_Mode_IN_FLOATING, GPIO_Speed_Low };
void GPIO_Init(GPIO_TypeDef *, GPIO_InitTypeDef *);
void GPIO_ResetBits(GPIO_TypeDef *, uint16_t);
void GPIO_SetBits(GPIO_TypeDef *, uint16_t);
uint8_t GPIO_ReadInputDataBit(GPIO_TypeDef *, uint16_t);
