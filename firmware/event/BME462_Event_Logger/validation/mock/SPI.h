#pragma once
#include <cstdint>
struct SpiMock {void setSCK(int){} void setTX(int){} void setRX(int){}};
inline SpiMock SPI1;
inline unsigned msNow = 0;
inline unsigned millis() { return msNow; }
inline void delay(unsigned) {}
inline constexpr int LED_BUILTIN = 13, HIGH = 1, LOW = 0;
inline void digitalWrite(int, int) {}
#define F(x) x
struct SerialMock { template <class T> void print(const T &) {} };
inline SerialMock Serial;
