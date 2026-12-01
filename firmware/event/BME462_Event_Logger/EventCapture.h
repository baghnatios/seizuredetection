#pragma once
#include "SDLogger.h"

// Compact core-0 prehistory. Each stream is drained in timestamp order to the
// SD queue. Headroom above ten seconds absorbs ordinary SD write stalls.
class EventCapture {
 public:
  void eeg(const LogRecord &r, bool falling, bool allowStart = true) {
    eeg_[eegEnd_++ % eegSize] = {r.timestampUs, r.sequence, r.acquisitionDrops,
                                 r.raw, r.score, r.decision, r.led};
    if (eegCount_ < eegSize) ++eegCount_;
    if (logState.load() != LOG_RECORDING) return;
    if (benchMode.load()) { enqueueLog(r); return; }
    if (r.decision & D_TRIGGER) {
      if (!active_ && allowStart) begin(r);
      // Alerts whose clips overlap have independent trigger indices in one clip.
      deadline_ = 0;
    }
    if (active_ && falling) deadline_ = r.timestampUs + contextUs;
  }

  void sensor(const LogRecord &r) {
    sensors_[sensorEnd_++ % sensorSize] = r;
    if (sensorCount_ < sensorSize) ++sensorCount_;
    if (benchMode.load()) enqueueLog(r);
  }

  // Used when an ISR gap invalidates the detector before the next sample.
  void endAlert(uint64_t timestamp) {
    if (active_ && !deadline_) deadline_ = timestamp + contextUs;
  }

  void pump(uint64_t now, uint32_t drops, bool stop) {
    if (logState.load() != LOG_RECORDING) {
      active_ = false;
      return;
    }
    if (active_) {
      if (stop && (!deadline_ || now < deadline_)) {
        deadline_ = now;
        flags_ |= MANUAL_STOP;
      }
      if (startPending_) {
        if (!enqueueLog(start_, false)) return;
        startPending_ = false;
      }
      keepCursor(eegRead_, eegEnd_, eegCount_);
      keepCursor(sensorRead_, sensorEnd_, sensorCount_);
      bool eegDone = false, sensorDone = false;
      for (unsigned i = 0; i < 64; ++i) {
        eegDone = eegRead_ == eegEnd_ ||
                  (deadline_ && eeg_[eegRead_ % eegSize].time > deadline_);
        sensorDone = sensorRead_ == sensorEnd_ ||
                     (deadline_ && sensors_[sensorRead_ % sensorSize].timestampUs > deadline_);
        if (eegDone && sensorDone) break;
        const bool chooseEeg = !eegDone && (sensorDone ||
           eeg_[eegRead_ % eegSize].time <= sensors_[sensorRead_ % sensorSize].timestampUs);
        if (chooseEeg) {
          const EegRow &x = eeg_[eegRead_ % eegSize];
          LogRecord row = {};
          row.type = LOG_EEG;
          row.timestampUs = x.time;
          row.sequence = x.sequence;
          row.acquisitionDrops = x.drops;
          row.raw = x.raw;
          row.score = x.score;
          row.decision = x.decision;
          row.led = x.led;
          if (!enqueueLog(row, false)) return;
          ++eegRead_;
        } else {
          if (!enqueueLog(sensors_[sensorRead_ % sensorSize], false)) return;
          ++sensorRead_;
        }
      }
      if (deadline_ && now >= deadline_ && eegDone && sensorDone) {
        LogRecord end = {};
        end.type = LOG_EVENT_END;
        end.timestampUs = deadline_;
        end.acquisitionDrops = drops;
        end.flags = flags_;
        if (!enqueueLog(end, false)) return;
        active_ = false;
      }
    }
    if (stop && !active_) stopLogRequested.store(true);
  }

 private:
  struct EegRow {
    uint64_t time;
    uint32_t sequence, drops;
    uint16_t raw, score;
    uint8_t decision, led;
  };
  static constexpr uint64_t contextUs = 10000000;
  static constexpr uint32_t eegSize = 4096, sensorSize = 512;
  EegRow eeg_[eegSize];
  LogRecord sensors_[sensorSize];
  uint32_t eegRead_ = 0, eegEnd_ = 0, eegCount_ = 0;
  uint32_t sensorRead_ = 0, sensorEnd_ = 0, sensorCount_ = 0;
  bool active_ = false, startPending_ = false;
  uint16_t flags_ = 0;
  uint64_t deadline_ = 0;
  LogRecord start_ = {};

  void keepCursor(uint32_t &read, uint32_t end, uint32_t count) {
    if (end - read > count) {
      read = end - count;
      flags_ |= HISTORY_LOST;
    }
  }
  void begin(const LogRecord &r) {
    const uint64_t left = r.timestampUs > contextUs ? r.timestampUs - contextUs : 0;
    eegRead_ = eegEnd_ - eegCount_;
    sensorRead_ = sensorEnd_ - sensorCount_;
    while (eegRead_ != eegEnd_ && eeg_[eegRead_ % eegSize].time < left) ++eegRead_;
    while (sensorRead_ != sensorEnd_ && sensors_[sensorRead_ % sensorSize].timestampUs < left) ++sensorRead_;
    flags_ = 0;
    if (r.timestampUs < contextUs || eegRead_ == eegEnd_ || sensorRead_ == sensorEnd_
          || eeg_[eegRead_ % eegSize].time > left + 6000
          || sensors_[sensorRead_ % sensorSize].timestampUs > left + 70000) flags_ |= PRE_SHORT;
    start_ = {};
    start_.type = LOG_EVENT_START;
    start_.timestampUs = r.timestampUs;
    start_.flags = flags_;
    start_.acquisitionDrops = eegRead_ == eegEnd_ ? r.acquisitionDrops : eeg_[eegRead_ % eegSize].drops;
    active_ = startPending_ = true;
  }
};
