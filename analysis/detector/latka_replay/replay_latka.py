"""Replay Łątka's EDFs and compare alert onsets with embedded point markers."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import sys

import numpy as np
from scipy import integrate, signal

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'holdout'))
from replay_tusz import collect, covered, sha256, write_csv
from detector import DraftDetector, load_adc
from replay_harness import ArraySource, EDFSource, replay

MONTAGES = (('F4', 'C4'), ('FP1', 'FP2'), ('FP2', 'T4'))
MARKER_WINDOW = 5.0
BANDS = ((.5, 4), (4, 8), (8, 13), (13, 25), (25, 45))


def read_metadata(path):
    with path.open('rb') as file:
        header = file.read(256)
        n = int(header[252:256])
        records = int(header[236:244])
        seconds = float(header[244:252])
        channel_header = file.read(int(header[184:192]) - 256)
        names = [channel_header[i*16:(i+1)*16].decode().strip() for i in range(n)]
        if 'EDF Annotations' not in names:
            return names, []
        attr = (16 + 80 + 5*8 + 80) * n
        sizes = [2*int(channel_header[attr+i*8:attr+(i+1)*8]) for i in range(n)]
        index = names.index('EDF Annotations')
        start = int(header[184:192]) + sum(sizes[:index])
        annotations = []
        for i in range(records):
            file.seek(start + i * sum(sizes))
            block = file.read(sizes[index])
            record_clock = float(block.split(b'\x14', 1)[0])
            if abs(record_clock - i*seconds) > 1e-6:
                raise ValueError('Unexpected EDF+ record timebase')
            for item in block.split(b'\0'):
                timing, *labels = item.split(b'\x14')
                if not any(labels):
                    continue
                stamp, _, duration = timing.partition(b'\x15')
                annotations.extend({'time_s': float(stamp), 'duration_s': float(duration) if duration else None,
                                    'text': label.decode('utf-8')} for label in labels if label)
    return names, sorted(annotations, key=lambda a: a['time_s'])


def channel_name(names, electrode):
    options = (electrode, f'EEG {electrode}-R')
    matching = [name for name in names if name.upper() in options]
    if len(matching) != 1:
        raise ValueError(f'Could not resolve {electrode}')
    return matching[0]


def profile(data, fs):
    freqs, powers = signal.welch(data, fs=fs, nperseg=round(4*fs), noverlap=round(2*fs))
    band_power = []
    for a, b in BANDS:
        bins = (freqs >= a) & (freqs <= b)
        band_power.append(integrate.trapezoid(powers[bins], freqs[bins]))
    relative = np.array(band_power) / sum(band_power)
    line = (freqs >= 59.75) & (freqs <= 60.25)
    line_fraction = integrate.trapezoid(powers[line], freqs[line])/integrate.trapezoid(powers, freqs)
    return {'relative_band_power': relative.tolist(), 'fraction_near_60hz': float(line_fraction)}


def quiet_segments(annotations, duration):
    for i, a in enumerate(annotations):
        text = a['text'].casefold()
        if 'oczy otwarte' not in text or a['time_s'] > duration - 22:
            continue
        start = a['time_s'] + 2
        end = start + 20
        conflicts = ('napad', 'incydent', 'epileptyczna', 'ruch ciała', 'oci zamknięte',
                     'oczy zamknięte', 'hiperwentylacja', 'fotostymulator', 'stimflash', 'eventbreak')
        if any(any(term in v['text'].casefold() for term in conflicts) for v in annotations[i+1:]
               if a['time_s'] <= v['time_s'] < end):
            continue
        if any(any(term in v['text'].casefold() for term in ('napad','incydent','epileptyczna'))
               for v in annotations[:i] if start - 10 <= v['time_s'] <= start):
            continue
        yield start, end


def marker_matches(markers, alarms, tolerance=MARKER_WINDOW):
    candidates = sorted((abs(start - marker['time_s']), i, j)
                        for i, marker in enumerate(markers)
                        for j, (start, _) in enumerate(alarms)
                        if abs(start - marker['time_s']) <= tolerance)
    used = set()
    match = {}
    for _, i, j in candidates:
        if i not in match and j not in used:
            match[i] = j
            used.add(j)
    return [{**marker, 'alert_s': alarms[match[i]][0] if i in match else None,
             'signed_offset_s': alarms[match[i]][0] - marker['time_s'] if i in match else None}
            for i, marker in enumerate(markers)]


def run(path):
    names, annotations = read_metadata(path)
    per_montage = []
    electrodes = ('F4', 'C4', 'FP1', 'FP2', 'T4')
    channels = tuple(channel_name(names, channel) for channel in electrodes)
    edf = EDFSource(path, channels)
    duration = edf.n_samples / edf.fs
    raw = dict(zip(electrodes, edf.read(0, edf.n_samples)))
    seizures = [a for a in annotations if a['text'].casefold().startswith('napad')]
    if any(a['duration_s'] for a in seizures):
        raise ValueError('Seizure intervals require interval scoring')
    for a,b in MONTAGES:
        montage = f'{a}-{b}'
        differential = raw[a] - raw[b]
        src = ArraySource(differential[None], edf.fs, (montage,))
        model = DraftDetector(montage, edf.fs)
        rows = list(replay(src, model))
        valid, alarms = collect(rows, duration, model.step_seconds)
        blocks = list(quiet_segments(annotations, duration)) if montage == 'FP1-FP2' else []
        per_montage.append({
            'montage': montage, 'valid_s': covered((0, duration), valid),
            'alerts': alarms, 'marker_matches': {version: marker_matches(seizures, v)
                                                 for version,v in alarms.items()},
            'eyes_open_profiles': [
                {'start_s': start, 'end_s': end,
                 **profile(differential[round(start*edf.fs):round(end*edf.fs)], edf.fs)}
                for start,end in blocks],
        })
    print('Completed', path.stem, flush=True)
    return {'recording': path.stem, 'duration_s': duration, 'fs_hz': edf.fs, 'sha256': sha256(path),
            'comment_counts': {prefix: sum(a['text'].casefold().startswith(prefix) for a in annotations)
                               for prefix in ('napad', 'incydent', 'aktywność epileptyczna')},
            'montages': per_montage}


def summarize(results):
    summary = []
    for pair in MONTAGES:
        m = '-'.join(pair)
        rows = [item for r in results for item in r['montages'] if item['montage'] == m]
        for version in ('original', 'revised'):
            matches = [v for item in rows for v in item['marker_matches'][version]]
            signed = [v['signed_offset_s'] for v in matches if v['signed_offset_s'] is not None]
            summary.append({'montage': m, 'rule': version,
                            'point_markers': len(matches), 'within_5_s': len(signed),
                            'within_2_s': sum(abs(v) <= 2 for v in signed),
                            'median_signed_offset_s': float(np.median(signed)) if signed else None,
                            'total_alerts_without_adjudication': sum(len(r['alerts'][version]) for r in rows),
                            'valid_h': sum(r['valid_s'] for r in rows)/3600})
    return summary


def compare_profiles(results, maya_paths):
    reference = []
    for path in maya_paths:
        data, _ = load_adc(path)
        reference.append({'recording': path.stem, **profile(data, 250)})
    comparisons = []
    for record in results:
        frontal = next(r for r in record['montages'] if r['montage'] == 'FP1-FP2')
        for quiet in frontal['eyes_open_profiles']:
            for ref in reference:
                a = np.array(quiet['relative_band_power'])
                b = np.array(ref['relative_band_power'])
                distance = float(np.linalg.norm(np.log10(a) - np.log10(b)))
                comparisons.append({'recording': record['recording'], 'maya': ref['recording'],
                                    'log_band_fraction_distance': distance, **quiet})
    return reference, sorted(comparisons, key=lambda r:r['log_band_fraction_distance'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True, type=Path)
    parser.add_argument('--maya', required=True, type=Path, nargs=2)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    paths = [args.data/f'p{i}.edf' for i in range(1,11)]
    if not all(p.is_file() for p in paths):
        parser.error('Expected all ten EDFs from EEG-records.zip')
    args.output.mkdir(parents=True, exist_ok=False)
    with ProcessPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(run, paths))
    summary = summarize(results)
    reference, comparisons = compare_profiles(results, args.maya)
    (args.output/'summary.json').write_text(json.dumps({
        'detector_sha256': sha256(BASE/'detector.py'),
        'recorded_hours': sum(r['duration_s'] for r in results)/3600,
        'recordings': results, 'summary': summary, 'maya_profiles': reference,
        'frontal_profile_comparison': comparisons,
    }, indent=2)+'\n')
    write_csv(args.output/'summary.csv', summary)
    write_csv(args.output/'marker_matches.csv', [
        {'recording': r['recording'], 'montage': m['montage'], 'rule': v, **marker}
        for r in results for m in r['montages'] for v, markers in m['marker_matches'].items()
        for marker in markers
    ])
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
