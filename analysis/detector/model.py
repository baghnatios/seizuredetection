"""Single public-source ONAB absence/SWD detector adaptation. No fitting required.
Install: pip install numpy scipy PyWavelets
Run: python model.py --info
Source: https://github.com/SKlunder/Real-time_absence_detection
Author code has no verified redistribution license; seek permission before distribution.
Published median thresholds; our causal alert adaptation is not clinically validated.
Output is binary SWD evidence, NOT a calibrated probability or clinical diagnosis.
"""
from dataclasses import asdict, dataclass
from pathlib import Path
import argparse
import json
import math
import numpy as np

@dataclass
class Decision:
    raw_score: float | None
    score_estimate: float | None  # Always None for this rule; no probability estimate.
    alarm: bool | None
    valid: bool
    reason: str = ''


class CausalAlert:
    """Open after high confirmations; close after low confirmations. No backfill."""
    def __init__(self, threshold, confirm, release, step):
        self.threshold, self.confirm, self.release, self.step = threshold, confirm, release, step
        self.reset()

    def reset(self):
        self.state = False
        self.high = self.low = 0
        self.last_time = None

    def update(self, end_time, score):
        if self.last_time is not None:
            if end_time <= self.last_time:
                raise ValueError('Decision times must increase')
            if end_time - self.last_time > self.step * 1.5:
                self.reset()
        self.last_time = end_time
        if score is None or not math.isfinite(score):
            self.state = False
            self.high = self.low = 0
            return None
        self.high = self.high + 1 if score >= self.threshold else 0
        self.low = self.low + 1 if score < self.threshold else 0
        if self.high >= self.confirm:
            self.state = True
        if self.low >= self.release:
            self.state = False
        return self.state


class AbsenceDetector:
    """ONAB past-window wavelet adaptation; binary spike-wave evidence, no probability.

    Source: https://github.com/SKlunder/Real-time_absence_detection
    Study: doi:10.1016/j.clinph.2025.2110771
    Adapter: no retrospective filling; artifacts invalid, not negative.
    Display stabilization: 3 highs to open, 8 lows to close at 8 Hz.
    """
    name = 'ONAB_causal_adaptation'
    fs = 256
    window_seconds = 1.25
    step_seconds = 0.125

    def __init__(self, channel='SIMULATED', fs=256):
        self.fs = int(fs)
        if self.fs != fs or fs < 64:
            raise ValueError('Expected integer sample rate >=64 Hz')
        from scipy import signal
        self.channels = (channel,)
        self.filter = signal.butter(3, [0.5 / (self.fs / 2), 25 / (self.fs / 2)], btype='band')
        self.alert = CausalAlert(0.5, confirm=3, release=8, step=0.125)

    def reset(self):
        self.alert.reset()

    def predict(self, samples, end_time):
        from scipy import signal
        import pywt
        samples = np.asarray(samples, dtype=float)
        if samples.shape != (1, round(self.fs * 1.25)):
            raise ValueError('Expected a single-channel 1.25-second window at the declared sample rate')
        if not np.isfinite(samples).all():
            self.alert.update(end_time, None)
            return Decision(None, None, None, False, 'nonfinite signal')
        b, a = self.filter
        filtered = signal.filtfilt(b, a, samples[0], padtype='odd',
                                   padlen=3 * (max(len(a), len(b)) - 1))
        resampled = signal.resample_poly(filtered, 64, self.fs, window=('kaiser', 5.0),
                                         padtype='constant')
        count = math.ceil(0.1 * 64)
        squares = np.cumsum(resampled ** 2)
        rms = np.sqrt((squares[count:] - squares[:-count]) / count)
        if np.any(rms > 700e-6):
            self.alert.update(end_time, None)
            return Decision(None, None, None, False, 'RMS artifact gate')
        frequencies = np.logspace(np.log10(2.5), np.log10(20), 31)
        scales = 5 * 64 / (2 * frequencies * np.pi)
        coefficients, _ = pywt.cwt(resampled, scales, 'morl',
                                    sampling_period=1 / 64, method='fft')
        magnitude = np.abs(coefficients)
        slow_mask = (magnitude[:12] > 1.2e-4).sum(axis=0).astype(bool)
        spikes = magnitude[26, slow_mask]
        peaks = spikes[signal.find_peaks(spikes, distance=12)[0]] if len(spikes) > 3 else []
        flag = float(np.sum(np.asarray(peaks) > 1.5e-5) > 3)
        return Decision(flag, None, self.alert.update(end_time, flag), True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--info', action='store_true')
    args = parser.parse_args()
    print(json.dumps({'model': AbsenceDetector.name, 'preferred_montage': 'F4-C4',
        'window_seconds': 1.25, 'step_seconds': 0.125, 'probability_available': False,
        'low_threshold': 1.2e-4, 'spike_threshold': 1.5e-5,
        'confirmation': 3, 'release': 8, 'clinical_absence_validation': False}, indent=2))
