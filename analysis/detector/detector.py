"""Bench replay of the EEG-led spike-wave detector draft."""
from dataclasses import dataclass
from pathlib import Path
import argparse
import csv
import hashlib
import json
import math
import sys

import numpy as np
from scipy import signal

from model import AbsenceDetector, CausalAlert, Decision
from replay_harness import ArraySource, replay, score

ADC_RATE = 250
MIN_REPEAT_CORRELATION = 0.60
MIN_REPEAT_ENERGY_RATIO = 0.65


@dataclass
class DraftDecision(Decision):
    original_alarm: bool | None = None
    repeat_correlation: float | None = None
    repeat_energy_ratio: float | None = None


class DraftDetector:
    """Require spike-wave evidence and a repeating waveform before an LED command."""

    window_seconds = AbsenceDetector.window_seconds
    step_seconds = AbsenceDetector.step_seconds

    def __init__(self, channel, fs):
        self.original = AbsenceDetector(channel, fs)
        self.channels = self.original.channels
        self.fs = self.original.fs
        self.repeat_filter = signal.butter(3, [2, 20], fs=fs, btype='bandpass')
        self.periods = range(math.ceil(fs / 5.5), math.floor(fs / 2.5) + 1)
        self.alert = CausalAlert(0.5, confirm=3, release=8, step=self.step_seconds)

    def reset(self):
        self.original.reset()
        self.alert.reset()

    @staticmethod
    def lag_similarity(samples, lag):
        first = samples[:-lag]
        second = samples[lag:]
        first = first - first.mean()
        second = second - second.mean()
        first_energy = float(first @ first)
        second_energy = float(second @ second)
        if min(first_energy, second_energy) == 0:
            return 0.0, 0.0
        correlation = float(first @ second) / math.sqrt(first_energy * second_energy)
        energy_ratio = min(first_energy, second_energy) / max(first_energy, second_energy)
        return correlation, energy_ratio

    def predict(self, samples, end_time):
        original = self.original.predict(samples, end_time)
        if not original.valid:
            self.alert.update(end_time, None)
            return DraftDecision(None, None, None, False, original.reason)

        correlation = None
        energy_ratio = None
        recurring = False
        if original.raw_score:
            filtered = signal.filtfilt(*self.repeat_filter, samples[0])
            comparisons = []
            for period in self.periods:
                one_cycle = self.lag_similarity(filtered, period)
                two_cycles = self.lag_similarity(filtered, 2 * period)
                comparisons.append((min(one_cycle[0], two_cycles[0]),
                                    min(one_cycle[1], two_cycles[1])))
            # Compare amplitude as well as shape at the same candidate period.
            eligible = [pair for pair in comparisons if pair[1] >= MIN_REPEAT_ENERGY_RATIO]
            correlation, energy_ratio = max(eligible or comparisons)
            recurring = bool(eligible) and correlation >= MIN_REPEAT_CORRELATION

        candidate = float(recurring)
        alarm = self.alert.update(end_time, candidate)
        return DraftDecision(candidate, None, alarm, True, original_alarm=original.alarm,
                             repeat_correlation=correlation, repeat_energy_ratio=energy_ratio)


def load_adc(path):
    with path.open(newline='') as file:
        fields = ('time_us', 'sample_index', 'eeg_raw')
        reader = csv.DictReader(file)
        if not set(fields).issubset(reader.fieldnames or ()):
            raise ValueError('Expected time_us, sample_index, and eeg_raw columns')
        rows = np.array([[int(row[key]) for key in fields] for row in reader], dtype=np.int64)
    if len(rows) < 2:
        raise ValueError('Expected at least two ADC samples')

    timestamps, sample_index, adc_counts = rows.T
    time_delta = np.diff(timestamps)
    sequence_delta = np.diff(sample_index)
    if np.any(time_delta <= 0) or np.any(sequence_delta <= 0):
        raise ValueError('ADC timestamps and sample indices must increase')
    period_us = 1_000_000 / ADC_RATE
    if not 0.9 <= np.median(time_delta / sequence_delta) / period_us <= 1.1:
        raise ValueError('Recording cadence does not match the 250 Hz logger')

    # Missed callbacks can leave a time gap without a sample-index jump.
    intervals = np.maximum(sequence_delta, np.rint(time_delta / period_us).astype(int))
    positions = np.r_[0, np.cumsum(intervals)]
    counts = np.full(int(positions[-1]) + 1, np.nan)
    off_rail = (adc_counts > 0) & (adc_counts < 4095)
    counts[positions[off_rail]] = adc_counts[off_rail]
    return counts, {
        'input_rows': len(rows),
        'missing_samples': len(counts) - len(rows),
        'rail_or_out_of_range_samples': int(np.count_nonzero(~off_rail)),
    }


def run(source, events, output, metadata):
    draft = DraftDetector(source.channels[0], source.fs)
    rows = list(replay(source, draft))
    duration = source.n_samples / source.fs
    baseline = [dict(row, alarm=row.get('original_alarm')) for row in rows]
    metrics = score(rows, events, duration, draft.step_seconds)
    baseline_metrics = score(baseline, events, duration, draft.step_seconds)
    invalid_seconds = sum(
        min(duration, rows[i+1]['available_seconds'] if i+1 < len(rows)
            else row['available_seconds'] + draft.step_seconds) - row['available_seconds']
        for i, row in enumerate(rows) if not row['valid'] and row['reason'] != 'warmup'
    )
    quality = {
        'recorded_seconds': duration,
        'valid_decision_seconds': metrics['event']['valid_scored_hours'] * 3600,
        'invalid_signal_seconds_after_warmup': invalid_seconds,
        'warmup_seconds': rows[0]['available_seconds'] + sum(
            min(duration, rows[i+1]['available_seconds']) - row['available_seconds']
            for i, row in enumerate(rows[:-1]) if row['reason'] == 'warmup'
        ),
    }
    result = {**metadata, 'fs_hz': source.fs, 'reference_events_seconds': events,
              'repeat_gate': {'minimum_correlation': MIN_REPEAT_CORRELATION,
                              'minimum_energy_ratio': MIN_REPEAT_ENERGY_RATIO},
              'quality': quality, 'original_rule': baseline_metrics, 'draft': metrics}
    output.mkdir(parents=True, exist_ok=False)
    columns = ('input_end_seconds', 'available_seconds', 'compute_ms', 'valid', 'raw_score',
               'repeat_correlation', 'repeat_energy_ratio', 'original_alarm', 'alarm',
               'led_command', 'reason')
    with (output / 'decisions.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(dict(row, led_command=int(row['valid'] and row['alarm'] is True)) for row in rows)
    (output / 'metrics.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({
        'run': output.name, 'reference_hits': metrics['event']['tp'],
        'original_unmatched_alerts': baseline_metrics['event']['fp'],
        'draft_unmatched_alerts': metrics['event']['fp'],
        'valid_seconds': round(quality['valid_decision_seconds'], 3),
        'invalid_seconds_after_warmup': round(invalid_seconds, 3),
        'onset_delays_seconds': metrics['event']['onset_delays_seconds'],
    }))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--adc', nargs='+', type=Path, help='250 Hz ADC CSVs recorded as non-event controls')
    inputs.add_argument('--labeled', type=Path, help='NPZ with signal_volts, fs, and events')
    parser.add_argument('--uv-per-count', nargs='+', type=float, metavar='SCALE',
                        help='Explicit input-referred µV per ADC count, or a list of replay assumptions')
    parser.add_argument('--output', required=True, type=Path, help='New directory for results')
    args = parser.parse_args()
    if bool(args.adc) != bool(args.uv_per_count):
        parser.error('--uv-per-count is required for ADC replay and only applies to ADC replay')
    if args.uv_per_count and (
        any(not math.isfinite(value) or value <= 0 for value in args.uv_per_count)
        or len(set(args.uv_per_count)) != len(args.uv_per_count)
    ):
        parser.error('ADC scales must be distinct, finite and positive')

    args.output.mkdir(parents=True, exist_ok=False)
    if args.labeled:
        with np.load(args.labeled) as data:
            fs = int(data['fs'].item())
            source = ArraySource(data['signal_volts'], fs, ('SIMULATED',))
            events = data['events'].tolist()
        if not all(0 <= start < end <= source.n_samples / fs for start, end in events):
            raise ValueError('Replay labels must be within the recording')
        runs = [(args.labeled.stem, source, events, {
            'input_file': args.labeled.name, 'input_sha256': hashlib.sha256(args.labeled.read_bytes()).hexdigest(),
            'reference': 'NPZ event annotations',
        })]
    else:
        runs = []
        for path in args.adc:
            counts, quality = load_adc(path)
            for scale in args.uv_per_count:
                volts = (counts - 2048) * (scale * 1e-6)
                source = ArraySource(volts[None, :], ADC_RATE, ('EXG_PILL',))
                runs.append((f'{path.stem}-{repr(scale)}uv', source, [], {
                    'input_file': path.name, 'input_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                    'input_referred_uv_per_count_assumed': scale, 'adc_samples': quality,
                    'reference': 'Instructed non-event control, with no independent annotations',
                }))
    for name, source, events, metadata in runs:
        run(source, events, args.output / name, metadata)


if __name__ == '__main__':
    main()
