#pragma once

#include <math.h>
#include <stdint.h>
#include "DetectorConstants.h"

struct EegDecision {
  float score;
  bool ready, valid, active, rising;
};

// Gravity-removed accelerometer RMS, updated once per 500 ms by the sketch.
class MotionGate {
 public:
  static constexpr float thresholdG = 0.06f;

  void observe(bool available, float rms) {
    available_ = available;
    if (available) blocked_ = rms >= thresholdG;
  }
  bool available() const { return available_; }
  bool blocked() const { return available_ && blocked_; }

 private:
  bool available_ = false, blocked_ = false;
};

class EegDetector {
 public:
  void reset() {
    samples_ = invalidUntil_ = 0;
    next_ = 375;
    decisionTick_ = 12;
    high_ = low_ = 0;
    active_ = false;
    for (auto &s : filter_) s[0] = s[1] = 0;
  }

  // Clear a pending confirmation on motion. An established alert uses the
  // usual release time, unless the EEG itself becomes invalid.
  void blockConfirmation() { high_ = 0; }

  EegDecision push(float sample, bool blocked) {
    using namespace ModelConstants;
    const bool finite = isfinite(sample);
    if (!finite) {
      invalidUntil_ = samples_ + 375;
      high_ = low_ = 0;
      active_ = false;
      sample = 0;
    }
    for (unsigned i = 0; i < 3; ++i) {
      const float *c = sos + 5 * i;
      float y = c[0] * sample + filter_[i][0];
      filter_[i][0] = c[1] * sample - c[3] * y + filter_[i][1];
      filter_[i][1] = c[2] * sample - c[4] * y;
      sample = y;
    }
    tail_[samples_ % 375] = sample;
    ++samples_;
    if (samples_ != next_) return {0, false, false, active_, false};
    ++decisionTick_;
    // round(k * 31.25) with ties to even, matching the 250 Hz Python replay.
    uint64_t q = decisionTick_ * 125;
    next_ = (q + 2 - ((q % 8) == 2)) / 4;
    if (samples_ <= invalidUntil_) {
      high_ = low_ = 0;
      active_ = false;
      return {0, true, false, false, false};
    }
    float score;
    if (!classify(score)) {
      high_ = low_ = 0;
      active_ = false;
      return {0, true, false, false, false};
    }
    bool before = active_;
    if (!blocked && score >= alertThreshold) {
      low_ = 0;
      if (high_ < 3) ++high_;
      if (high_ == 3) active_ = true;
    } else {
      high_ = 0;
      if (low_ < 8) ++low_;
      if (low_ == 8) active_ = false;
    }
    return {score, true, true, active_, active_ && !before};
  }

 private:
  void fft() {
    using namespace ModelConstants;
    for (unsigned i = 1, j = 0; i < 256; ++i) {
      unsigned bit = 128;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i >= j) continue;
      float x = re_[i]; re_[i] = re_[j]; re_[j] = x;
    }
    for (unsigned width = 2; width <= 256; width *= 2) {
      const unsigned half = width / 2, stride = 256 / width;
      for (unsigned start = 0; start < 256; start += width) {
        for (unsigned j = 0; j < half; ++j) {
          unsigned a = start + j, b = a + half, k = j * stride;
          float r = wr[k] * re_[b] - wi[k] * im_[b];
          float u = wr[k] * im_[b] + wi[k] * re_[b];
          re_[b] = re_[a] - r; im_[b] = im_[a] - u;
          re_[a] += r; im_[a] += u;
        }
      }
    }
  }

  float correlation(unsigned lag) const {
    float dot = 0, a = 0, b = 0;
    for (unsigned i = 0; i + lag < 96; ++i) {
      float first = unit_[i], second = unit_[i + lag];
      dot += first * second; a += first * first; b += second * second;
    }
    const float norm = sqrtf(a * b);
    return norm > 0 ? dot / norm : 0;
  }

  float fraction(unsigned begin, unsigned end, float total) const {
    return (power_[end + 1] - power_[begin]) / total;
  }

  bool classify(float &score) {
    using namespace ModelConstants;
    float mean = 0;
    for (unsigned i = 0; i < 96; ++i) {
      unit_[i] = tail_[(samples_ - offsets[i]) % 375];
      mean += unit_[i];
    }
    mean /= 96;
    float energy = 0;
    for (float &x : unit_) { x -= mean; energy += x * x; }
    if (energy <= 1e-36f) return false;
    const float invRms = sqrtf(96 / energy);
    for (unsigned i = 0; i < 256; ++i) {
      im_[i] = 0;
      if (i < 96) {
        unit_[i] *= invRms;
        re_[i] = unit_[i] * taper[i];
      } else re_[i] = 0;
    }
    fft();
    power_[0] = 0;
    for (unsigned i = 0; i <= 100; ++i)
      power_[i + 1] = power_[i] + re_[i] * re_[i] + im_[i] * im_[i];
    const float total = power_[101] - power_[4];
    if (total <= 1e-10f) return false;
    float best = -1, first = 0, second = 0, third = 0, periodicity = 0;
    unsigned selected = 10;
    for (unsigned k = 10; k < 22; ++k) {
      const float f = fraction(k - 2, k + 2, total);
      const float s = fraction(2*k - 3, 2*k + 3, total);
      const float t = fraction(3*k - 3, 3*k + 3, total);
      const unsigned lag = lags[k - 10];
      const float p = fminf(correlation(lag), correlation(2 * lag));
      const float rank = (f+s+t) * (0.55f + 0.45f*fmaxf(p, 0));
      if (rank > best) {
        best = rank; first = f; second = s; third = t; periodicity = p; selected = k;
      }
    }
    score = 0;
    if (first < 0.13f || second + third < 0.045f) return true;
    float rough = 0, sharp = 0, left = 0, right = 0;
    for (unsigned i = 0; i < 96; ++i) {
      const float x = unit_[i];
      if (i < 48) left += x*x; else right += x*x;
      if (i) {
        const float diff = x - unit_[i - 1];
        rough += diff*diff;
        sharp = fmaxf(sharp, fabsf(diff));
      }
    }
    const float x[] = {
      fraction(5,23,total), first, second, third, first + second + third, periodicity,
      selected * 0.25f, logf(0.01f + rough/95), logf(0.01f + sharp),
      logf(0.001f + fraction(76,100,total)),
      fabsf(logf((0.001f + left/48)/(0.001f + right/48))),
    };
    float logit = coefficients[0];
    for (unsigned i = 0; i < 11; ++i) {
      float z = fmaxf(-6, fminf(6, (x[i] - center[i]) / scale[i]));
      logit += coefficients[1+i] * z + coefficients[12+i] * z*z;
    }
    score = 1 / (1 + expf(-logit));
    return true;
  }

  uint64_t samples_ = 0, invalidUntil_ = 0, next_ = 375, decisionTick_ = 12;
  unsigned high_ = 0, low_ = 0;
  bool active_ = false;
  float filter_[3][2] = {}, tail_[375] = {};
  float unit_[96], re_[256], im_[256], power_[102];
};
