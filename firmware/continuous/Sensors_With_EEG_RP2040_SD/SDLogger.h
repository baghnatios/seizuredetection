#pragma once
#include <SPI.h>
#include <SdFat.h>
#include <atomic>
#include <pico/time.h>
#include <string.h>

// Only core 1 accesses SPI1, SdFat and the files. Core 0 owns all sensors/Serial.
// Separate stack avoids splitting the normal core-0 stack in half.
bool core1_separate_stack = true;

enum LogState : uint32_t { LOG_STARTING, LOG_RECORDING, LOG_STOPPING, LOG_STOPPED, LOG_ERROR };
enum LogType : uint8_t { LOG_EEG, LOG_SENSORS };
struct LogRecord {
  uint64_t timestampUs;
  uint32_t sequence, acquisitionDrops, plotDrops, queueDrops;
  float movement, temperature, humidity, bpm, intervalMs, irAC;
  uint32_t rawIR, rawRed;
  uint16_t raw, flags;
  uint8_t type, led, conditions;
};
std::atomic<LogState> logState{LOG_STARTING};
std::atomic<bool> stopLogRequested{false}, startLogRequested{false};
std::atomic<uint32_t> logQueueDrops{0}, logErrorCode{0}, logSession{0};
// Single producer (loop core 0), single consumer (loop1). Never enqueue in an ISR.
constexpr uint32_t LOG_QUEUE_SIZE = 1024;
LogRecord logRecords[LOG_QUEUE_SIZE];
std::atomic<uint32_t> logHead{0}, logTail{0};

void enqueueLog(LogRecord record) {
  if (logState.load() != LOG_RECORDING || stopLogRequested.load()) return;
  uint32_t head = logHead.load();
  uint32_t next = (head + 1) & (LOG_QUEUE_SIZE - 1);
  if (next == logTail.load()) { logQueueDrops.fetch_add(1); return; }
  record.queueDrops = logQueueDrops.load();
  logRecords[head] = record;
  logHead.store(next);
}
bool popLog(LogRecord &record) {
  uint32_t tail = logTail.load();
  if (tail == logHead.load()) return false;
  record = logRecords[tail];
  logTail.store((tail + 1) & (LOG_QUEUE_SIZE - 1));
  return true;
}

SdFs logSD;
FsFile eegFile, sensorFile;
SdSpiConfig logSDConfig(23, DEDICATED_SPI, SD_SCK_MHZ(16), &SPI1);
char eegWriteBuffer[4096], sensorWriteBuffer[4096];
size_t eegWriteUsed = 0, sensorWriteUsed = 0;
uint32_t lastLogSync = 0;

bool writeLogBuffer(FsFile &file, char *buffer, size_t &used) {
  if (!used) return true;
  if (file.write((const uint8_t *)buffer, used) != used) return false;
  used = 0;
  return true;
}
bool appendLogLine(FsFile &file, char *buffer, size_t &used, const char *line, int count) {
  if (count <= 0 || count >= 512) return false;
  if (used + (size_t)count > 4096 && !writeLogBuffer(file, buffer, used)) return false;
  memcpy(buffer + used, line, count);
  used += count;
  return true;
}
bool syncLogFiles() {
  if (!writeLogBuffer(eegFile, eegWriteBuffer, eegWriteUsed)) return false;
  if (!writeLogBuffer(sensorFile, sensorWriteBuffer, sensorWriteUsed)) return false;
  return eegFile.sync() && sensorFile.sync();
}
void failLog(uint32_t error) {
  logErrorCode.store(error);
  logState.store(LOG_ERROR); // Stop producer before abandoning the session.
  eegFile.close();
  sensorFile.close();
}
void openLogSession() {
  logState.store(LOG_STARTING);
  stopLogRequested.store(false);
  logErrorCode.store(0);
  logHead.store(0); logTail.store(0); logQueueDrops.store(0);
  eegWriteUsed = sensorWriteUsed = 0;
  // Explicit board wiring: internal card uses SPI1 object / hardware SPI0.
  SPI1.setSCK(18); SPI1.setTX(19); SPI1.setRX(20);
  if (!logSD.begin(logSDConfig)) { failLog(1); return; }
  char eegName[16], sensorName[16];
  bool found = false;
  for (uint32_t session = 0; session < 10000; ++session) {
    snprintf(eegName, sizeof(eegName), "EEG%04u.CSV", (unsigned)session);
    snprintf(sensorName, sizeof(sensorName), "SEN%04u.CSV", (unsigned)session);
    if (!logSD.exists(eegName) && !logSD.exists(sensorName)) {
      logSession.store(session); found = true; break;
    }
  }
  if (!found) { failLog(2); return; }
  // Exclusive creation: never truncate or overwrite an existing recording.
  if (!eegFile.open(eegName, O_WRONLY | O_CREAT | O_EXCL)
      || !sensorFile.open(sensorName, O_WRONLY | O_CREAT | O_EXCL)) {
    failLog(3); return;
  }
  const char *eegHeader = "time_us,sample_index,eeg_raw,acquisition_drop_events,log_queue_drops\n";
  const char *sensorHeader = "time_us,movement_rms_g,temp_f,humidity_pct,hr_bpm,hr_interval_ms,ir_ac,raw_ir,raw_red,movement_valid,environment_valid,ppg_fresh,contact,hr_available,hr_stable,mpu_found,aht_found,ppg_found,event_led,conditions_passing,acquisition_drop_events,plot_drops,log_queue_drops\n";
  size_t e = strlen(eegHeader), s = strlen(sensorHeader);
  if (eegFile.write((const uint8_t *)eegHeader, e) != e
      || sensorFile.write((const uint8_t *)sensorHeader, s) != s
      || !syncLogFiles()) { failLog(4); return; }
  lastLogSync = millis();
  logState.store(LOG_RECORDING);
}
void setup1() {
  delay(100);
  openLogSession();
}
void loop1() {
  LogState state = logState.load();
  if (state == LOG_ERROR || state == LOG_STOPPED) {
    if (startLogRequested.exchange(false)) openLogSession();
    else delay(1);
    return;
  }
  if (stopLogRequested.load()) logState.store(LOG_STOPPING);
  LogRecord record;
  if (popLog(record)) {
    char line[512];
    int n;
    if (record.type == LOG_EEG) {
      n = snprintf(line, sizeof(line), "%llu,%lu,%u,%lu,%lu\n",
        (unsigned long long)record.timestampUs, (unsigned long)record.sequence,
        (unsigned)record.raw,
        (unsigned long)record.acquisitionDrops, (unsigned long)record.queueDrops);
      if (!appendLogLine(eegFile, eegWriteBuffer, eegWriteUsed, line, n)) { failLog(4); return; }
    } else {
      n = snprintf(line, sizeof(line),
        "%llu,%.5f,%.2f,%.2f,%.2f,%.2f,%.2f,%lu,%lu,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%lu,%lu,%lu\n",
        (unsigned long long)record.timestampUs, (double)record.movement,
        (double)record.temperature, (double)record.humidity, (double)record.bpm,
        (double)record.intervalMs, (double)record.irAC,
        (unsigned long)record.rawIR, (unsigned long)record.rawRed,
        (unsigned)((record.flags>>0)&1), (unsigned)((record.flags>>1)&1),
        (unsigned)((record.flags>>2)&1), (unsigned)((record.flags>>3)&1),
        (unsigned)((record.flags>>4)&1), (unsigned)((record.flags>>5)&1),
        (unsigned)((record.flags>>6)&1), (unsigned)((record.flags>>7)&1),
        (unsigned)((record.flags>>8)&1), (unsigned)record.led, (unsigned)record.conditions,
        (unsigned long)record.acquisitionDrops, (unsigned long)record.plotDrops,
        (unsigned long)record.queueDrops);
      if (!appendLogLine(sensorFile, sensorWriteBuffer, sensorWriteUsed, line, n)) { failLog(4); return; }
    }
  } else if (logState.load() == LOG_STOPPING) {
    if (!syncLogFiles()) { failLog(4); return; }
    bool eegClosed = eegFile.close();
    bool sensorClosed = sensorFile.close();
    if (!eegClosed || !sensorClosed) { failLog(4); return; }
    logState.store(LOG_STOPPED);
    return;
  } else {
    delay(1);
  }
  if (millis() - lastLogSync >= 1000) {
    if (!syncLogFiles()) { failLog(4); return; }
    lastLogSync = millis();
  }
}
void printLogStatus() {
  LogState state = logState.load();
  Serial.print(F(" | SD: "));
  switch (state) {
    case LOG_STARTING: Serial.print(F("INITIALIZING")); break;
    case LOG_RECORDING: Serial.print(F("RECORDING")); break;
    case LOG_STOPPING: Serial.print(F("SAVING - wait")); break;
    case LOG_STOPPED: Serial.print(F("STOPPED - safe to remove card")); break;
    default: Serial.print(F("ERROR ")); Serial.print(logErrorCode.load()); break;
  }
  if (state == LOG_RECORDING || state == LOG_STOPPING || state == LOG_STOPPED) {
    char names[40];
    unsigned session = logSession.load();
    snprintf(names, sizeof(names), " EEG%04u.CSV + SEN%04u.CSV", session, session);
    Serial.print(names);
  }
  Serial.print(F(" | SD queue drops: ")); Serial.print(logQueueDrops.load());
}

// Red onboard D13 LED is reserved for SD status; D5 keeps the event rule.
void updateLoggingLED() {
  LogState state = logState.load();
  uint32_t now = millis();
  bool on = state == LOG_STOPPED;
  if (state == LOG_RECORDING) on = (now % 1000) < 500;
  if (state == LOG_STOPPING) on = (now % 100) < 50;
  if (state == LOG_ERROR) on = (now % 200) < 100;
  digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
}
