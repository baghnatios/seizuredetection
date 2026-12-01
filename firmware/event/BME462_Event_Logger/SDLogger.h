#pragma once

#include <SPI.h>
#include <SdFat.h>
#include <atomic>
#include <pico/time.h>
#include <stdio.h>
#include <string.h>

bool core1_separate_stack = true;

enum LogState : uint32_t { LOG_STARTING, LOG_RECORDING, LOG_STOPPING, LOG_STOPPED, LOG_ERROR };
enum LogType : uint8_t { LOG_EEG, LOG_SENSORS, LOG_EVENT_START, LOG_EVENT_END };
struct LogRecord {
  uint64_t timestampUs;
  uint32_t sequence, acquisitionDrops, plotDrops, queueDrops;
  float movement, temperature, humidity, bpm, intervalMs, irAC;
  uint32_t rawIR, rawRed;
  uint16_t raw, flags, score;
  uint8_t type, led, decision;
};
enum DecisionFlag : uint8_t {
  D_READY = 1, D_VALID = 2, D_MOTION_AVAILABLE = 4, D_BLOCKED = 8, D_TRIGGER = 16
};
enum CaptureFlag : uint16_t { PRE_SHORT = 1, HISTORY_LOST = 2, MANUAL_STOP = 4 };
constexpr char MODEL_ID[] = "bme462-hard-shape-085-r1";
// Set to Fp2-T8 before flashing only if the contacts were actually moved.
constexpr char MONTAGE_ID[] = "Fp1-Fp2";

std::atomic<LogState> logState{LOG_STARTING};
std::atomic<bool> stopLogRequested{false}, startLogRequested{false}, benchRequested{false};
std::atomic<bool> benchMode{false}, fileOpen{false};
std::atomic<uint32_t> logQueueDrops{0}, logErrorCode{0}, logSession{0};

// Only core 0 enqueues, only core 1 consumes. ISR never queues or touches SD.
constexpr uint32_t LOG_QUEUE_SIZE = 512;
LogRecord logRecords[LOG_QUEUE_SIZE];
std::atomic<uint32_t> logHead{0}, logTail{0};

bool enqueueLog(LogRecord record, bool countFull = true) {
  if (logState.load() != LOG_RECORDING || stopLogRequested.load()) return false;
  uint32_t head = logHead.load();
  const uint32_t next = (head + 1) & (LOG_QUEUE_SIZE - 1);
  if (next == logTail.load()) {
    if (countFull) logQueueDrops.fetch_add(1);
    return false;
  }
  record.queueDrops = logQueueDrops.load();
  logRecords[head] = record;
  logHead.store(next);
  return true;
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
uint32_t lastLogSync = 0, nextClipId = 1, triggerIndex = 0, initialDrops = 0;
uint64_t triggerUs = 0;
uint16_t clipFlags = 0;
bool openIsEvent = false;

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
  return writeLogBuffer(eegFile, eegWriteBuffer, eegWriteUsed)
      && writeLogBuffer(sensorFile, sensorWriteBuffer, sensorWriteUsed)
      && eegFile.sync() && sensorFile.sync();
}
void failLog(uint32_t error) {
  logErrorCode.store(error);
  logState.store(LOG_ERROR);
  if (eegFile.isOpen()) eegFile.close();
  if (sensorFile.isOpen()) sensorFile.close();
  fileOpen.store(false);
}

bool scanEventIds() {
  FsFile root, entry;
  if (!root.open("/", O_RDONLY)) return false;
  nextClipId = 1;
  while (entry.openNext(&root, O_RDONLY)) {
    char name[32];
    if (entry.getName(name, sizeof(name)) && strlen(name) >= 8
        && strncmp(name, "EVT", 3) == 0) {
      const bool digits = name[3]>='0' && name[3]<='9' && name[4]>='0' && name[4]<='9'
                       && name[5]>='0' && name[5]<='9' && name[6]>='0' && name[6]<='9';
      const char *suffix = name + 7;
      if (digits && (!strcmp(suffix, "_EEG.CSV") || !strcmp(suffix, "_SEN.CSV")
                     || !strcmp(suffix, ".TXT"))) {
        uint32_t id = (name[3]-'0')*1000 + (name[4]-'0')*100 + (name[5]-'0')*10 + name[6]-'0';
        if (id >= nextClipId) nextClipId = id + 1;
      }
    }
    if (!entry.close()) { root.close(); return false; }
  }
  return root.close();
}

bool openPair(bool event, uint32_t id) {
  char eegName[24], sensorName[24];
  if (event) {
    snprintf(eegName, sizeof(eegName), "EVT%04u_EEG.CSV", (unsigned)id);
    snprintf(sensorName, sizeof(sensorName), "EVT%04u_SEN.CSV", (unsigned)id);
  } else {
    snprintf(eegName, sizeof(eegName), "EEG%04u.CSV", (unsigned)id);
    snprintf(sensorName, sizeof(sensorName), "SEN%04u.CSV", (unsigned)id);
  }
  if (!eegFile.open(eegName, O_WRONLY | O_CREAT | O_EXCL)
      || !sensorFile.open(sensorName, O_WRONLY | O_CREAT | O_EXCL)) return false;
  eegWriteUsed = sensorWriteUsed = 0;
  const char *eh = "time_us,sample_index,eeg_raw,acquisition_drop_events,log_queue_drops,relative_us,decision_ready,decision_valid,score,motion_available,motion_blocked,event_led,trigger,trigger_index\n";
  const char *sh = "time_us,movement_rms_g,temp_f,humidity_pct,hr_bpm,hr_interval_ms,ir_ac,raw_ir,raw_red,movement_valid,environment_valid,ppg_fresh,contact,hr_available,hr_stable,mpu_found,aht_found,ppg_found,event_led,motion_blocked,acquisition_drop_events,plot_drops,log_queue_drops,relative_us\n";
  const size_t a = strlen(eh), b = strlen(sh);
  if (eegFile.write((const uint8_t *)eh, a) != a
      || sensorFile.write((const uint8_t *)sh, b) != b || !syncLogFiles()) return false;
  openIsEvent = event;
  logSession.store(id);
  fileOpen.store(true);
  lastLogSync = millis();
  return true;
}

bool closePair(const LogRecord *end = nullptr) {
  if (!syncLogFiles()) return false;
  const bool a = eegFile.close(), b = sensorFile.close();
  if (!a || !b) return false;
  if (openIsEvent) {
    if (!end) return false;
    char name[24], text[512];
    snprintf(name, sizeof(name), "EVT%04u.TXT", (unsigned)logSession.load());
    const unsigned flags = end->flags | clipFlags;
    int n = snprintf(text, sizeof(text),
      "clip_id=%u\nmodel=%s\nmontage=%s\ntrigger_us=%llu\nend_us=%llu\n"
      "alerts=%u\nrequested_pre_post_seconds=10\nmotion_threshold_g=0.06\n"
      "prehistory_short=%u\nhistory_lost=%u\nmanual_stop=%u\n"
      "acquisition_drops_during_clip=%u\ncomplete=1\n",
      (unsigned)logSession.load(), MODEL_ID, MONTAGE_ID, (unsigned long long)triggerUs,
      (unsigned long long)end->timestampUs, (unsigned)triggerIndex,
      !!(flags & PRE_SHORT), !!(flags & HISTORY_LOST), !!(flags & MANUAL_STOP),
      (unsigned)(end->acquisitionDrops - initialDrops));
    FsFile info;
    if (n <= 0 || n >= (int)sizeof(text) || !info.open(name, O_WRONLY | O_CREAT | O_EXCL))
      return false;
    const bool wrote = info.write((const uint8_t *)text, n) == (size_t)n && info.sync();
    const bool closed = info.close();
    if (!wrote || !closed) return false;
  }
  fileOpen.store(false);
  return true;
}

void armLogger() {
  logState.store(LOG_STARTING);
  stopLogRequested.store(false);
  logErrorCode.store(0);
  logHead.store(0); logTail.store(0); logQueueDrops.store(0);
  benchMode.store(benchRequested.load());
  SPI1.setSCK(18); SPI1.setTX(19); SPI1.setRX(20);
  if (!logSD.begin(logSDConfig)) { failLog(1); return; }
  if (benchMode.load()) {
    char a[16], b[16];
    uint32_t id = 0;
    for (; id < 10000; ++id) {
      snprintf(a, sizeof(a), "EEG%04u.CSV", (unsigned)id);
      snprintf(b, sizeof(b), "SEN%04u.CSV", (unsigned)id);
      if (!logSD.exists(a) && !logSD.exists(b)) break;
    }
    if (id == 10000 || !openPair(false, id)) { failLog(2); return; }
  } else if (!scanEventIds()) { failLog(2); return; }
  logState.store(LOG_RECORDING);
}

bool writeRecord(const LogRecord &r) {
  if (r.type == LOG_EVENT_START) {
    if (fileOpen.load() || nextClipId > 9999) return false;
    triggerUs = r.timestampUs;
    triggerIndex = 0;
    initialDrops = r.acquisitionDrops;
    clipFlags = r.flags;
    return openPair(true, nextClipId++);
  }
  if (r.type == LOG_EVENT_END) return fileOpen.load() && closePair(&r);
  if (!fileOpen.load()) return false;
  char line[512], relative[32] = "";
  if (openIsEvent) {
    const long long rel = (long long)r.timestampUs - (long long)triggerUs;
    snprintf(relative, sizeof(relative), "%lld", rel);
  }
  if (r.type == LOG_EEG) {
    char score[12] = "";
    if ((r.decision & (D_VALID | D_READY)) == (D_VALID | D_READY))
      snprintf(score, sizeof(score), "%u.%04u", (unsigned)(r.score/10000), (unsigned)(r.score%10000));
    if (r.decision & D_TRIGGER) ++triggerIndex;
    int n = snprintf(line, sizeof(line), "%llu,%u,%u,%u,%u,%s,%u,%u,%s,%u,%u,%u,%u,%u\n",
      (unsigned long long)r.timestampUs, (unsigned)r.sequence, (unsigned)r.raw,
      (unsigned)r.acquisitionDrops, (unsigned)r.queueDrops, relative,
      !!(r.decision&D_READY), !!(r.decision&D_VALID), score, !!(r.decision&D_MOTION_AVAILABLE),
      !!(r.decision&D_BLOCKED), (unsigned)r.led, !!(r.decision&D_TRIGGER), (unsigned)triggerIndex);
    return appendLogLine(eegFile, eegWriteBuffer, eegWriteUsed, line, n);
  }
  int n = snprintf(line, sizeof(line), "%llu,%.5f,%.2f,%.2f,%.2f,%.2f,%.2f,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%s\n",
    (unsigned long long)r.timestampUs, (double)r.movement, (double)r.temperature,
    (double)r.humidity, (double)r.bpm, (double)r.intervalMs, (double)r.irAC,
    (unsigned)r.rawIR, (unsigned)r.rawRed, !!(r.flags&1), !!(r.flags&2), !!(r.flags&4),
    !!(r.flags&8), !!(r.flags&16), !!(r.flags&32), !!(r.flags&64), !!(r.flags&128),
    !!(r.flags&256), (unsigned)r.led, !!(r.decision&D_BLOCKED), (unsigned)r.acquisitionDrops,
    (unsigned)r.plotDrops, (unsigned)r.queueDrops, relative);
  return appendLogLine(sensorFile, sensorWriteBuffer, sensorWriteUsed, line, n);
}

void setup1() { delay(100); armLogger(); }
void loop1() {
  LogState state = logState.load();
  if (state == LOG_ERROR || state == LOG_STOPPED) {
    if (startLogRequested.exchange(false)) armLogger(); else delay(1);
    return;
  }
  if (stopLogRequested.load()) logState.store(LOG_STOPPING);
  LogRecord record;
  if (popLog(record)) {
    if (!writeRecord(record)) { failLog(4); return; }
  } else if (logState.load() == LOG_STOPPING) {
    if (fileOpen.load() && !closePair()) { failLog(4); return; }
    logState.store(LOG_STOPPED);
    return;
  } else delay(1);
  if (fileOpen.load() && millis() - lastLogSync >= 1000) {
    if (!syncLogFiles()) { failLog(4); return; }
    lastLogSync = millis();
  }
}

void printLogStatus() {
  const LogState state = logState.load();
  Serial.print(F(" | SD: "));
  switch (state) {
    case LOG_STARTING: Serial.print(F("INITIALIZING")); break;
    case LOG_RECORDING:
      Serial.print(benchMode.load() ? F("BENCH CONTINUOUS") :
                   fileOpen.load() ? F("SAVING EVENT") : F("ARMED, EVENT ONLY"));
      if (fileOpen.load()) { Serial.print(F(" #")); Serial.print(logSession.load()); }
      break;
    case LOG_STOPPING: Serial.print(F("SAVING - wait")); break;
    case LOG_STOPPED: Serial.print(F("STOPPED - safe to remove card")); break;
    default: Serial.print(F("ERROR ")); Serial.print(logErrorCode.load()); break;
  }
  Serial.print(F(" | SD queue drops: ")); Serial.print(logQueueDrops.load());
}

void updateLoggingLED() {
  const LogState state = logState.load();
  const uint32_t now = millis();
  bool on = state == LOG_STOPPED;
  if (state == LOG_RECORDING) on = fileOpen.load() && !benchMode.load()
                                  ? (now % 240) < 120 : (now % 1000) < 500;
  if (state == LOG_STOPPING) on = (now % 100) < 50;
  if (state == LOG_ERROR) on = (now % 200) < 100;
  digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
}
