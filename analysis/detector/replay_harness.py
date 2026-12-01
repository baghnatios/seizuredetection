"""Replay acquired EEG windows and compare alerts with explicitly confirmed absence/SWD interval labels.

Install: pip install numpy scipy PyWavelets
Run: python replay_harness.py --edf recording.edf --labels reviewed-absence.json
     python replay_harness.py --edf recording.edf --labels reviewed-absence.json --realtime
Outputs go to a separate new --output folder (default replay_output).
Without --labels or --summary, output predictions but do not invent negative labels.
--summary explicitly scores generic seizures, never confirmed absence performance.
Default accelerated replay uses virtual endpoints; --realtime measures availability.
"""
from pathlib import Path
from dataclasses import asdict
import argparse
import csv
import json
import math
import re
import time
import numpy as np
from model import Decision, AbsenceDetector


class ArraySource:
    def __init__(self, data, fs, channels):
        self.data = np.asarray(data, dtype=float)
        self.fs, self.channels = fs, tuple(channels)
        if self.data.ndim != 2 or len(self.channels) != self.data.shape[0]:
            raise ValueError('Invalid signal shape')
        self.n_samples = self.data.shape[1]

    def read(self, start, end):
        return self.data[:, start:end].copy()


class EDFSource:
    """Continuous 16-bit EDF, original scaling, explicit unique channel selection."""
    def __init__(self, path, channels):
        self.path = Path(path)
        with self.path.open('rb') as file:
            fixed = file.read(256)
            if len(fixed) != 256 or fixed[:8].strip() != b'0' or b'EDF+D' in fixed[192:236]:
                raise ValueError('Expected continuous 16-bit EDF')
            count = int(fixed[252:256])
            self.header = int(fixed[184:192])
            records = int(fixed[236:244])
            seconds = float(fixed[244:252])
            if count <= 0 or self.header != 256 * (count + 1) or seconds <= 0:
                raise ValueError('Invalid EDF header')
            remainder = file.read(self.header - 256)
        if len(remainder) != self.header - 256:
            raise ValueError('Truncated header')
        position = 0

        def field(width):
            nonlocal position
            values = [remainder[position + i * width:position + (i + 1) * width]
                      .decode('ascii').strip() for i in range(count)]
            position += count * width
            return values

        names = field(16)
        field(80)
        units = field(8)
        physical_min, physical_max = [np.array(list(map(float, field(8)))) for _ in range(2)]
        digital_min, digital_max = [np.array(list(map(float, field(8)))) for _ in range(2)]
        field(80)
        samples = np.array(list(map(int, field(8))))
        self.indices = []
        for channel in channels:
            if names.count(channel) != 1:
                raise ValueError('Missing or duplicate channel: ' + channel)
            self.indices.append(names.index(channel))
        factors = {'uV': 1e-6, 'µV': 1e-6, 'mV': 1e-3, 'V': 1.0}
        for i in self.indices:
            if (units[i] not in factors or samples[i] <= 0 or
                    not np.isfinite([physical_min[i], physical_max[i]]).all() or
                    physical_max[i] <= physical_min[i] or digital_max[i] <= digital_min[i]):
                raise ValueError('Invalid selected channel units/scaling')
        if len(set(samples[self.indices])) != 1 or np.any(samples <= 0):
            raise ValueError('Unsupported sample rates')
        self.record_bytes = int(2 * samples.sum())
        payload = self.path.stat().st_size - self.header
        if payload < 0 or payload % self.record_bytes:
            raise ValueError('Malformed EDF payload')
        actual = payload // self.record_bytes
        if records == -1:
            records = actual
        if records != actual or records < 1:
            raise ValueError('Record count mismatch')
        self.samples_per_record = int(samples[self.indices[0]])
        self.fs = self.samples_per_record / seconds
        self.n_samples = records * self.samples_per_record
        self.channels = tuple(channels)
        self.byte_offsets = np.r_[0, np.cumsum(samples[:-1])] * 2
        self.scale = np.divide(physical_max - physical_min, digital_max - digital_min,
                               out=np.zeros(count), where=digital_max != digital_min)
        self.offset = physical_min - self.scale * digital_min
        self.factors = [factors[units[i]] for i in self.indices]

    def read(self, start, end):
        if not 0 <= start <= end <= self.n_samples:
            raise ValueError('Read outside recording')
        result = np.empty((len(self.indices), end - start))
        with self.path.open('rb') as file:
            cursor = start
            while cursor < end:
                record, local = divmod(cursor, self.samples_per_record)
                size = min(end - cursor, self.samples_per_record - local)
                for k, index in enumerate(self.indices):
                    file.seek(self.header + record * self.record_bytes +
                              int(self.byte_offsets[index]) + local * 2)
                    payload = file.read(size * 2)
                    if len(payload) != size * 2:
                        raise ValueError('Truncated EEG samples')
                    digital = np.frombuffer(payload, dtype='<i2').astype(float)
                    result[k, cursor - start:cursor - start + size] = (
                        digital * self.scale[index] + self.offset[index]) * self.factors[k]
                cursor += size
        return result


def replay(source, detector, realtime=False, seconds=None):
    """Detector sees only the acquired trailing window. Labels never enter here."""
    if source.fs != detector.fs or source.channels != detector.channels:
        raise ValueError('Source does not match the detector input contract')
    window = round(detector.window_seconds * source.fs)
    step = round(detector.step_seconds * source.fs)
    stop = source.n_samples if seconds is None else min(source.n_samples, round(seconds * source.fs))
    if stop < step:
        raise ValueError('No complete decision interval')
    detector.reset()
    origin = time.perf_counter()
    for k in range(1, math.floor(stop / source.fs / detector.step_seconds) + 1):
        end = round(k * detector.step_seconds * source.fs)
        endpoint = end / source.fs
        if realtime:
            time.sleep(max(0, origin + endpoint - time.perf_counter()))
        if end < window:
            before = time.perf_counter()
            decision = Decision(None, None, None, False, 'warmup')
        else:
            data = source.read(end - window, end)
            before = time.perf_counter()
            decision = detector.predict(data, endpoint)
        compute_ms = (time.perf_counter() - before) * 1000
        available = time.perf_counter() - origin if realtime else endpoint
        yield {'input_end_seconds': endpoint, 'available_seconds': available,
               'compute_ms': compute_ms, **asdict(decision)}


def score(rows, events, duration, step):
    """State metrics at availability; one-to-one event overlap; retain events with signal gaps; no cooldown."""
    rows = list(rows)
    if events is None:
        return {'labels_available': False, 'decision_count': len(rows), 'accuracy_scored': False}
    events = [e for e in events if e[0] < duration]

    def label(t):
        if not 0 <= t < duration:
            return None
        return int(any(a <= t < b for a, b in events))

    known = [(r, label(np.nextafter(r['available_seconds'], -np.inf))) for r in rows if r['valid']]
    known = [(r, y) for r, y in known if y is not None]
    counts = {'tp': 0, 'fp': 0, 'fn': 0, 'tn': 0}
    for row, target in known:
        counts[('tp' if target else 'fp') if row['alarm'] else ('fn' if target else 'tn')] += 1
    supports, alarms = [], []
    for i, row in enumerate(rows):
        start = row['available_seconds']
        next_time = rows[i + 1]['available_seconds'] if i + 1 < len(rows) else start + step
        end = min(duration, start + 2 * step, next_time)
        if not row['valid'] or start < 0 or end <= start:
            continue
        supports.append((start, end))
        if row['alarm']:
            if alarms and math.isclose(alarms[-1][1], start, abs_tol=1e-9):
                alarms[-1] = (alarms[-1][0], end)
            else:
                alarms.append((start, end))
    merged = []
    for start, end in supports:
        if merged and start <= merged[-1][1] + 1e-9:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    incomplete = [e for e in events if not any(a <= e[0] and b >= e[1] for a,b in merged)]
    # Primary event analysis retains signal-gap events. Invalid windows do not
    # silently remove a clinical reference event from the sensitivity denominator.
    eligible = [e for e in events if 0 <= e[0] < e[1] <= duration]
    excluded = [e for e in events if e not in eligible]
    overlaps = lambda a, b: a[0] < b[1] and a[1] > b[0]
    usable = [a for a in alarms if not any(overlaps(a, e) for e in excluded)]
    matches = {}

    def assign(event_index, seen):
        for alarm_index, alarm in enumerate(usable):
            if alarm_index in seen or not overlaps(alarm, eligible[event_index]):
                continue
            seen.add(alarm_index)
            if alarm_index not in matches or assign(matches[alarm_index], seen):
                matches[alarm_index] = event_index
                return True
        return False

    for event_index in range(len(eligible)):
        assign(event_index, set())
    hits = len(matches)
    false = sum(not any(overlaps(a, e) for e in eligible) for a in usable)
    duplicates = len(usable) - hits - false
    hours = sum(b - a for a, b in merged) / 3600
    ratio = lambda a, b: a / b if b else None
    return {'labels_available': True, 'decision_count': len(rows), 'scored_decisions': len(known),
            'invalid_or_unlabeled_decisions': len(rows) - len(known),
            'current_state': {**counts, 'precision': ratio(counts['tp'], counts['tp'] + counts['fp']),
                              'recall': ratio(counts['tp'], counts['tp'] + counts['fn'])},
            'event': {'eligible_reference_events': len(eligible), 'excluded_reference_events': len(excluded),
                      'tp': hits, 'fn': len(eligible) - hits, 'fp': false,
                      'incomplete_signal_coverage_events': len(incomplete),
                      'duplicate_alarms': duplicates, 'excluded_alarms': len(alarms) - len(usable),
                      'precision': ratio(hits, hits + false + duplicates), 'recall': ratio(hits, len(eligible)),
                      'valid_scored_hours': hours, 'false_alarms_per_hour': ratio(false, hours),
                      'onset_delays_seconds': [max(0, usable[a][0] - eligible[e][0])
                                               for a, e in sorted(matches.items())]}}


def save_run(rows, events, duration, step, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)  # Preserve previous runs.
    rows = list(rows)
    for row in rows:
        for field, time_field in [('label_at_input_end', 'input_end_seconds'), ('label_at_availability', 'available_seconds')]:
            t = np.nextafter(row[time_field], -np.inf)
            row[field] = (int(any(a <= t < b for a, b in events))
                          if events is not None and 0 <= t < duration else None)
    with (output / 'predictions.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    metrics = score(rows, events, duration, step)
    metrics['reference_events_seconds'] = events
    metrics['timing_scope'] = 'See availability timestamps; accelerated mode uses virtual endpoints'
    (output / 'metrics.json').write_text(json.dumps(metrics, indent=2))
    return metrics


class BipolarSource:
    """Subtract common-reference electrodes; never invent a missing montage."""
    def __init__(self, edf, positive, negative):
        self.source = EDFSource(edf, (positive, negative))
        self.fs, self.n_samples = self.source.fs, self.source.n_samples
        self.channels = ('F4-C4',)
    def read(self, start, end):
        x = self.source.read(start, end)
        return x[0:1] - x[1:2]


def read_generic_seizure_labels(summary, filename, duration):
    """Original CHB-MIT timing; auxiliary generic-seizure test, never absence labels."""
    blocks = re.split(r'File Name:\s*', Path(summary).read_text())[1:]
    blocks = [b for b in blocks if b.splitlines()[0].strip() == filename]
    if len(blocks) != 1:
        raise ValueError('Recording not unique in summary')
    block = blocks[0]
    count = re.search(r'Number of Seizures in File:\s*(\d+)', block)
    starts = re.findall(r'Seizure(?: \d+)? Start Time:\s*(\d+) seconds', block)
    ends = re.findall(r'Seizure(?: \d+)? End Time:\s*(\d+) seconds', block)
    if count is None or len(starts) != int(count[1]) or len(starts) != len(ends):
        raise ValueError('Incomplete original annotations')
    events = sorted((float(a), float(b)) for a,b in zip(starts,ends))
    if any(not 0 <= a < b <= duration for a,b in events):
        raise ValueError('Invalid seizure timing')
    if any(a[1] > b[0] for a,b in zip(events,events[1:])):
        raise ValueError('Overlapping annotations')
    return events


def read_absence_labels(path, duration):
    """JSON full-recording exhaustive annotation; unknown intervals must be adjudicated.
    Schema: {label_type: typical_absence|electrographic_swd, exhaustive: true,
             provenance: nonempty source, events: [[start,end], ...]}.
    SWD labels measure electrographic detection, not clinical responsiveness.
    """
    data = json.loads(Path(path).read_text())
    if data.get('label_type') not in ('typical_absence', 'electrographic_swd'):
        raise ValueError('Explicit absence/SWD label_type required; generic seizure is insufficient')
    if data.get('exhaustive') is not True or not data.get('provenance'):
        raise ValueError('Need exhaustive reviewed labels and their provenance to score background')
    events = sorted(tuple(map(float, e)) for e in data['events'])
    if any(len(e) != 2 or not 0 <= e[0] < e[1] <= duration for e in events):
        raise ValueError('Invalid event timing')
    if any(a[1] > b[0] for a,b in zip(events,events[1:])):
        raise ValueError('Overlapping annotation intervals')
    return events


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--edf', type=Path, required=True)
    parser.add_argument('--channel', default='F4-C4')
    parser.add_argument('--positive', help='Positive common-reference electrode')
    parser.add_argument('--negative', help='Negative common-reference electrode')
    parser.add_argument('--summary', type=Path, help='Original CHB generic-seizure annotations; explicitly NOT absence')
    parser.add_argument('--labels', type=Path, help='Confirmed absence/SWD JSON, not generic CHB summary')
    parser.add_argument('--output', type=Path, default=Path('replay_output'))
    parser.add_argument('--realtime', action='store_true')
    parser.add_argument('--seconds', type=float)
    args = parser.parse_args()
    if bool(args.positive) != bool(args.negative):
        parser.error('Supply both positive and negative electrodes')
    source = (BipolarSource(args.edf, args.positive, args.negative) if args.positive
              else EDFSource(args.edf, (args.channel,)))
    if args.labels and args.summary:
        parser.error('Choose confirmed absence labels OR generic seizure summary')
    detector = AbsenceDetector(source.channels[0], source.fs)
    duration = source.n_samples / source.fs
    events = (read_absence_labels(args.labels, duration) if args.labels else
              read_generic_seizure_labels(args.summary, args.edf.name, duration) if args.summary else None)
    stop = duration if args.seconds is None else min(duration, args.seconds)
    metrics = save_run(replay(source, detector, args.realtime, args.seconds), events,
                       stop, detector.step_seconds, args.output)
    metrics['label_scope'] = ('confirmed_absence_or_swd' if args.labels else
                              'generic_seizure_auxiliary_NOT_absence' if args.summary else 'unlabeled')
    (args.output / 'metrics.json').write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics, indent=2))
