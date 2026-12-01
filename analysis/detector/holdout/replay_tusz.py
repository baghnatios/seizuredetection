"""Replay a fixed TUSZ cohort with the frozen detector and score alert onsets."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import detector
from replay_harness import ArraySource, EDFSource, replay

MONTAGES = {
    'F4-C4': ('F4', 'C4'),
    'FP1-FP2': ('FP1', 'FP2'),
    'FP2-T4': ('FP2', 'T4'),
    'FP1-T3': ('FP1', 'T3'),
}
VERSION = 'TUSZ v2.0.6'


def sha256(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def annotations(path):
    lines = path.read_text().splitlines()
    duration = float(next(line.split('=')[1].split()[0] for line in lines if line.startswith('# duration')))
    rows = list(csv.DictReader(line for line in lines if line and not line.startswith('#')))
    return duration, rows


def merge(intervals):
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def read_reference(path, duration, cohort):
    annotated_duration, typed = annotations(path.with_suffix('.csv'))
    binary_duration, binary = annotations(path.with_suffix('.csv_bi'))
    if max(abs(t - duration) for t in (annotated_duration, binary_duration)) > 0.001:
        raise ValueError('EDF and annotation durations disagree')

    def intervals(rows):
        ranges = [(float(r['start_time']), float(r['stop_time'])) for r in rows]
        if any(not 0 <= a < b <= duration + 0.001 for a, b in ranges):
            raise ValueError('Annotation outside the recording')
        return merge((a, min(b, duration)) for a, b in ranges)

    absence = intervals([r for r in typed if r['label'] == 'absz'])
    seizures = intervals([r for r in binary if r['label'] == 'seiz'])
    if bool(absence) != (cohort == 'absence') or (cohort == 'background' and seizures):
        raise ValueError('Labels do not match the frozen cohort')
    if any(not any(c <= a + 0.001 and d >= b - 0.001 for c, d in seizures) for a,b in absence):
        raise ValueError('Absence labels are not covered by binary seizure annotations')
    return absence, seizures


def common_reference_channels(path, electrodes):
    with path.open('rb') as file:
        header = file.read(256)
        channel_count = int(header[252:256])
        fields = file.read(16 * channel_count)
    names = [fields[i:i+16].decode('ascii').strip() for i in range(0, len(fields), 16)]
    candidates = [tuple(f'EEG {electrode}-{ref}' for electrode in electrodes) for ref in ('REF', 'LE')]
    matches = [pair for pair in candidates if all(names.count(channel) == 1 for channel in pair)]
    if len(matches) != 1:
        raise ValueError(f'No unique common-reference pair for {electrodes}')
    return matches[0]


def collect(rows, duration, step):
    valid = []
    alarms = {'original': [], 'revised': []}
    for i, row in enumerate(rows):
        start = row['available_seconds']
        stop = rows[i+1]['available_seconds'] if i+1 < len(rows) else start+step
        stop = min(duration, stop)
        if not row['valid'] or start >= stop:
            continue
        valid.append((start, stop))
        for model, field in [('original', 'original_alarm'), ('revised', 'alarm')]:
            if row.get(field):
                alarms[model].append((start, stop))
    return merge(valid), {model: merge(intervals) for model, intervals in alarms.items()}


def covered(interval, spans):
    a, b = interval
    return sum(max(0.0, min(b, d) - max(a, c)) for c,d in spans if c < b and d > a)


def classify(absence, seizures, valid, alarms):
    matched = {}
    episodes = []
    for start, stop in alarms:
        event_index = next((i for i, (a,b) in enumerate(absence) if a <= start < b), None)
        if event_index is not None:
            category = 'duplicate' if event_index in matched else 'detected_absence'
            matched.setdefault(event_index, start)
        elif any(a <= start < b for a,b in seizures):
            category = 'other_seizure'
        else:
            category = 'false_alert'
        episodes.append({'start_s': start, 'end_s': stop, 'classification': category,
                         'absence_event_index': event_index})
    event_rows = []
    for i, (a,b) in enumerate(absence):
        alert = matched.get(i)
        event_rows.append({'event_index': i, 'onset_s': a, 'end_s': b,
                           'first_alert_s': alert, 'delay_s': None if alert is None else alert-a,
                           'valid_seconds_during_event': covered((a,b), valid),
                           'carry_in': any(start < a < stop for start,stop in alarms)})
    return event_rows, episodes


def process(root, record, montages):
    path = root / record['path']
    outputs = []
    for montage in montages:
        electrodes = MONTAGES[montage]
        channels = common_reference_channels(path, electrodes)
        eeg = EDFSource(path, channels)
        duration = eeg.n_samples / eeg.fs
        absence, seizures = read_reference(path, duration, record['cohort'])
        signal = eeg.read(0, eeg.n_samples)
        source = ArraySource(signal[0:1] - signal[1:2], eeg.fs, (montage,))
        model = detector.DraftDetector(montage, eeg.fs)
        rows = list(replay(source, model))
        valid, alarms = collect(rows, duration, model.step_seconds)
        valid_seconds = covered((0,duration), valid)
        valid_background_seconds = valid_seconds - sum(covered(interval, valid) for interval in seizures)
        for version, alerts in alarms.items():
            event_rows, episodes = classify(absence, seizures, valid, alerts)
            outputs.append({
                **record, 'montage': montage, 'model': version, 'edf_channels': channels,
                'fs': eeg.fs, 'duration_s': duration, 'valid_seconds': valid_seconds,
                'valid_background_seconds': max(0.0, valid_background_seconds),
                'invalid_windows_by_reason': dict(Counter(r['reason'] for r in rows if not r['valid'])),
                'events': event_rows, 'alerts': episodes,
            })
    return {'path': record['path'], 'signals': outputs, 'edf_sha256': sha256(path),
            'typed_labels_sha256': sha256(path.with_suffix('.csv')),
            'binary_labels_sha256': sha256(path.with_suffix('.csv_bi'))}


def summarize(records, montages):
    output = []
    for cohort in ('all', 'absence', 'background'):
        for montage in montages:
            for model in ('original', 'revised'):
                subset = [r for r in records if r['montage'] == montage and r['model'] == model
                          and (cohort == 'all' or r['cohort'] == cohort)]
                if not subset:
                    continue
                coverage_hours = sum(r['valid_seconds'] for r in subset) / 3600
                background_hours = sum(r['valid_background_seconds'] for r in subset) / 3600
                events = [e for r in subset for e in r['events']]
                delays = [e['delay_s'] for e in events if e['delay_s'] is not None]
                categories = Counter(a['classification'] for r in subset for a in r['alerts'])
                subject_groups = {}
                for r in subset:
                    subject = Path(r['path']).parts[2]
                    subject_groups.setdefault(subject, []).extend(r['events'])
                output.append({
                    'cohort': cohort, 'montage': montage, 'model': model, 'recordings': len(subset),
                    'subjects': len(subject_groups),
                    'subjects_with_absence': sum(bool(e) for e in subject_groups.values()),
                    'subjects_with_detected_absence': sum(any(e['delay_s'] is not None for e in events)
                                                          for events in subject_groups.values()),
                    'recorded_hours': sum(r['duration_s'] for r in subset) / 3600,
                    'valid_hours': coverage_hours, 'valid_background_hours': background_hours,
                    'events': len(events), 'detected': len(delays), 'missed': len(events)-len(delays),
                    'missed_with_carry_in': sum(e['carry_in'] and e['delay_s'] is None for e in events),
                    'events_zero_coverage': sum(e['valid_seconds_during_event'] <= 1e-9 for e in events),
                    'false_alerts': categories['false_alert'],
                    'false_alerts_per_valid_background_hour': categories['false_alert']/background_hours
                                                             if background_hours else None,
                    'other_seizure_alerts': categories['other_seizure'],
                    'duplicate_alerts': categories['duplicate'],
                    'delay_median_s': float(np.median(delays)) if delays else None,
                    'delay_p90_s': float(np.percentile(delays, 90)) if delays else None,
                    'delay_min_s': min(delays, default=None),
                    'delay_max_s': max(delays, default=None),
                })
    return output


def write_csv(path, rows):
    if rows:
        with path.open('w', newline='') as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True, type=Path, help='TUSZ v2.0.6 root')
    parser.add_argument('--output', required=True, type=Path, help='New results directory')
    parser.add_argument('--cohort', type=Path, default=HERE/'cohort.json')
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--montages', nargs='+', choices=MONTAGES, default=['F4-C4', 'FP1-FP2'])
    args = parser.parse_args()
    cohort = json.loads(args.cohort.read_text())
    if cohort['dataset'] != VERSION:
        parser.error(f'Expected {VERSION}')
    all_paths = [r['path'] for r in cohort['recordings']]
    if len(set(all_paths)) != len(all_paths) or len(set(args.montages)) != len(args.montages):
        parser.error('Recording paths and montages must be unique')
    manifest = [args.cohort, HERE.parent/'detector.py', Path(__file__),
                detector.SUPPORT/'code/model.py', detector.SUPPORT/'code/replay_harness.py']
    hashes = {path.name: sha256(path) for path in manifest}
    args.output.mkdir(parents=True, exist_ok=False)
    completed, errors = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(process, args.data, r, args.montages): r['path']
                   for r in cohort['recordings']}
        for future in as_completed(futures):
            path = futures[future]
            try:
                result = future.result()
            except (ValueError, OSError, UnicodeError) as error:
                errors.append({'path': path, 'error': str(error)})
                print('FAILED', path, str(error), flush=True)
            else:
                completed.append(result)
                print(f'Completed {len(completed)}/{len(futures)}', Path(path).stem, flush=True)
    if any(sha256(path) != hashes[path.name] for path in manifest):
        raise RuntimeError('Replay code or cohort changed during evaluation')
    completed.sort(key=lambda item: item['path'])
    signals = [r for item in completed for r in item['signals']]
    summary = summarize(signals, args.montages)
    (args.output/'summary.json').write_text(json.dumps({
        'dataset': VERSION, 'frozen_file_sha256': hashes, 'montages': args.montages,
        'recordings_requested': len(all_paths), 'recordings_completed': len(completed),
        'errors': errors, 'summary': summary,
    }, indent=2) + '\n')
    (args.output/'recordings.json').write_text(json.dumps(completed, indent=2) + '\n')
    write_csv(args.output/'summary.csv', summary)
    for key in ('events', 'alerts'):
        write_csv(args.output/f'{key}.csv', [
            {'recording': Path(r['path']).stem, 'cohort': r['cohort'],
             'montage': r['montage'], 'model': r['model'], **event}
            for r in signals for event in r[key]
        ])
    if errors:
        sys.exit(1)


if __name__ == '__main__':
    main()
