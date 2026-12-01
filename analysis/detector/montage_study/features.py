"""Causal, polarity-invariant features for single-channel absence EEG replay."""
import numpy as np
from scipy import signal

STEP = 0.125
WINDOW = 1.5
FREQS = np.fft.rfftfreq(256, 1 / 64)
# At 64 Hz with a 256-point FFT, these bins span 2.50–5.25 Hz.
CANDIDATES = np.arange(10, 22)
LAGS = np.round(64 / FREQS[CANDIDATES]).astype(int)
TAPER = np.hanning(round(WINDOW * 64))
EPS = np.finfo(float).tiny

NAMES = (
    'log_rms', 'slow_fraction', 'fundamental_fraction', 'second_fraction',
    'third_fraction', 'harmonic_fraction', 'periodicity', 'fundamental_hz',
    'log_roughness', 'log_sharpness', 'log_broadband_ratio', 'log_half_energy_ratio',
)
RELATIVE_COLUMNS = (0, 2, 5, 6, 10)


def _features(windows):
    """Power and autocorrelation use only samples inside the trailing window."""
    windows = windows - windows.mean(axis=1, keepdims=True)
    rms = np.sqrt(np.mean(windows ** 2, axis=1))
    # Positive floor handles constant signals. Runs with zero energy are invalid.
    unit = windows / np.maximum(rms[:, None], 1e-30)
    ps = np.abs(np.fft.rfft(unit * TAPER, n=256, axis=1)) ** 2
    total = np.maximum(ps[:, 4:101].sum(axis=1), EPS)
    s = np.pad(np.cumsum(ps, axis=1), ((0, 0), (1, 0)))
    k = CANDIDATES

    def band(center, half_width):
        return (s[:, center + half_width + 1] - s[:, center - half_width]) / total[:, None]

    first = band(k, 2)
    second = band(2 * k, 3)
    third = band(3 * k, 3)
    # Two whole cycles are a stricter test of repetition than a single lag.
    # Use absolute amplitude from neither recording nor electrode pair.
    def correlation(lags):
        values = []
        for lag in lags:
            a, b = unit[:, :-lag], unit[:, lag:]
            dot = np.sum(a * b, axis=1)
            norm = np.sqrt(np.sum(a * a, axis=1) * np.sum(b * b, axis=1))
            values.append(dot / np.maximum(norm, EPS))
        return np.asarray(values).T

    periodicity = np.minimum(correlation(LAGS), correlation(2 * LAGS))
    harmonic = first + second + third
    best = np.argmax(harmonic * (0.55 + 0.45 * np.maximum(periodicity, 0)), axis=1)
    ix = np.arange(len(windows))
    f, h2, h3 = (v[ix, best] for v in (first, second, third))
    energy_left = np.mean(unit[:, :48] ** 2, axis=1)
    energy_right = np.mean(unit[:, 48:] ** 2, axis=1)
    return np.column_stack((
        np.log(np.maximum(rms, 1e-30)),
        ps[:, 5:24].sum(axis=1) / total,
        f, h2, h3, f + h2 + h3, periodicity[ix, best],
        FREQS[k[best]],
        np.log(0.01 + np.mean(np.diff(unit, axis=1) ** 2, axis=1)),
        np.log(0.01 + np.max(np.abs(np.diff(unit, axis=1)), axis=1)),
        np.log(0.001 + ps[:, 76:101].sum(axis=1) / total),
        np.abs(np.log((0.001 + energy_left) / (0.001 + energy_right))),
    ))


def extract(values, fs):
    """Return endpoint times, base features and past-only background differences."""
    values = np.asarray(values, dtype=float)
    finite = np.isfinite(values)
    cleaned = np.where(finite, values, 0.0)
    # The causal filter runs once and uses only current/earlier ADC samples.
    sos = signal.butter(3, [0.85, 27], fs=fs, btype='bandpass', output='sos')
    filtered = signal.sosfilt(sos, cleaned)
    ends = np.rint(np.arange(1, int(len(values) / fs / STEP) + 1) * STEP * fs).astype(int)
    ends = ends[ends >= round(WINDOW * fs)]
    times = ends / fs
    # A 1.5-second feature window uses 96 points at 64 Hz. Index backward
    # from each causal endpoint so the computation never sees future samples.
    offsets = np.rint(np.arange(1, round(WINDOW * 64) + 1) * fs / 64).astype(int)
    starts = ends - round(WINDOW * fs)
    # Prefix counts let us reject the entire native-rate window if it crosses
    # a missing sample, even when the sampled feature points skip that sample.
    missing = np.r_[0, np.cumsum(~finite)]
    valid = missing[ends] == missing[starts]
    raw = np.empty((len(ends), len(NAMES)), dtype=float)
    for offset in range(0, len(ends), 1024):
        batch = ends[offset:offset + 1024]
        raw[offset:offset + len(batch)] = _features(filtered[batch[:, None] - offsets[::-1]])
    valid &= raw[:, 0] > np.log(1e-25)
    # Compare to a median of prior valid windows, 4–64 seconds behind the present.
    # Until 8 seconds of baseline exist, the relative feature contribution is zero.
    residuals = np.zeros((len(ends), len(RELATIVE_COLUMNS)))
    rel = raw[:, RELATIVE_COLUMNS]
    for i in range(0, len(ends), 16):
        end = i - 32
        if end <= 0:
            continue
        start = max(0, end - 480)
        past = rel[start:end][valid[start:end]]
        if len(past) >= 64:
            residuals[i:i + 16] = rel[i:i + 16] - np.median(past, axis=0)
    return times, valid, raw, residuals


def design(raw, residuals, mode):
    """Exclude absolute RMS so coefficients transfer across gains and polarity."""
    return np.column_stack((raw[:, 1:], residuals)) if mode == 'adaptive' else raw[:, 1:]
