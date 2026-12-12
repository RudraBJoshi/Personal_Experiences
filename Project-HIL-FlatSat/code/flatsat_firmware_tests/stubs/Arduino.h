#pragma once
#include <stdint.h>
#include <stdio.h>
#include <math.h>
#include <string.h>
#define PI 3.14159265358979323846
#define INPUT 0
#define RISING 3
#define F(x) x
#define digitalPinToInterrupt(p) (p)
typedef void (*isr_t)();
extern isr_t g_isr; extern uint32_t g_micros;
static inline uint32_t micros() { return g_micros; }
static inline void pinMode(int, int) {}
static inline void attachInterrupt(int, isr_t f, int) { g_isr = f; }
struct SerialStub { template<class T> void println(T v) { (void)v; } template<class T> void print(T v) { (void)v; } } extern Serial;
