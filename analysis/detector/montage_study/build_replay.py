"""Build the offline comparison from the frozen model and existing recordings."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

from study import HERE, PAIRS, common_reference_channels, load_adc, spans
from verify import freeze, replay_input
from replay_harness import EDFSource

DEMO = HERE.parent / 'demo'
TEMPLE_START = 927
TEMPLE_STOP = 940
TEMPLE_EVENT = (932.2155, 936.2928)
ADC_UV_PER_COUNT = 1.0


def waveform_bins(samples, duration):
    """Preserve sample extrema while keeping the browser file small."""
    sample_count = len(samples)
    count = min(sample_count, max(1200, round(duration * 12)))
    edges = np.linspace(0, sample_count, count + 1, dtype=int)
    bins = []
    for start, stop in zip(edges[:-1], edges[1:]):
        values = samples[start:stop]
        finite = values[np.isfinite(values)]
        if len(finite):
            bins.append([round(float(finite.min()), 1), round(float(finite.max()), 1)])
        else:
            bins.append(None)
    return bins

ROOT = HERE.parents[2]


def make_case(name, detail, unit, r, episodes, displayed, lo=0, hi=None, events=()):
    hi = r['duration'] if hi is None else hi
    t = r['t']
    stops = np.r_[t[1:], r['duration']]
    durations = [(max(lo,float(t[i]))-lo, min(hi,float(stops[j-1]))-lo)
                 for i,j in spans(r['valid']) if stops[j-1] > lo and t[i] < hi]
    shown_alerts = [(max(a,lo)-lo,min(b,hi)-lo) for a,b in episodes if a < hi and b > lo]
    delays = [next((a-start for a,_ in shown_alerts if start <= a < end),None)
              for start,end in events]
    if any(delay is None for delay in delays):
        raise ValueError(f'{name}: expected an alert during every displayed event')
    return {
        'name': name, 'detail': detail, 'unit': unit, 'duration': hi-lo,
        'valid': durations, 'validSeconds': sum(b-a for a,b in durations),
        'alerts': shown_alerts, 'events': events, 'delays': delays or None,
        'waveform': waveform_bins(displayed, hi-lo),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--tusz-dir', type=Path, default=ROOT/'data/clinical/tusz_v2.0.6')
    args = p.parse_args()
    model, threshold = freeze(ROOT/'data/aggregates/frozen_model.json','hard-shape')
    cases = []
    with np.load(ROOT/'data/generated/generated_signal.npz') as z:
        x, fs, refs = z['signal_volts'][0], int(z['fs']), z['events'].tolist()
    r, _, _, e = replay_input(x,fs,model,threshold,'generated','generated')
    generated = make_case('Generated · two seizures',
        'Test signal · two scripted events · same detector settings as the other replays',
        'µV', r,e,x*1e6,events=refs)
    if generated['delays'] != [1.375,1.375] or len(generated['alerts']) != 2:
        raise RuntimeError('Unexpected generated replay outcome')
    generated['speed'] = '2'
    cases.append(generated)

    temple_dir = args.tusz_dir
    file = next(temple_dir.rglob('aaaaafcf_s009_t009.edf'))
    for pair, displayed, expected in zip(PAIRS, ('Fp1–Fp2', 'Fp2–T8'), (2.0345,2.9095)):
        source=EDFSource(file,common_reference_channels(file,tuple(pair.split('-'))))
        a,b=source.read(0,source.n_samples)
        x=a-b
        r, _, _, e=replay_input(x,source.fs,model,threshold,'Temple',pair)
        lo, hi = TEMPLE_START, TEMPLE_STOP
        case = make_case(f'Temple · {displayed}', 'Same labeled clinical event on both electrode pairs',
            'µV',r,e,x[round(lo*source.fs):round(hi*source.fs)]*1e6,lo,hi,
            events=[[start-lo,end-lo] for start,end in [TEMPLE_EVENT]])
        if abs(case['delays'][0]-expected)>1e-8:
            raise RuntimeError(f'Unexpected clinical replay delay for {pair}')
        cases.append(case)

    for name,label in [('EEG0003','still'),('EEG0004','blinking')]:
        counts,_ = load_adc(ROOT/f'data/cap/{name}.CSV')
        r, _, _, e = replay_input(counts-2048,250,model,threshold,name,'cap')
        if e:
            raise RuntimeError(f'Unexpected alert in {name}')
        cases.append(make_case(f'Maya · {label}','Our cap · two forehead contacts',
            'centered ADC counts',r,e, counts-np.nanmedian(counts)))
    html=(DEMO/'template.html').read_text()
    html=html.replace('__REPLAY_DESCRIPTION__','Two generated events, one clinical event on two electrode pairs, and two cap recordings.')
    html=html.replace('__REPLAY_DATA__',json.dumps(cases,separators=(',',':')))
    args.output.write_text(html)
    for case in cases:
        print(case['name'],len(case['alerts']),'alerts',case['delays'])


if __name__ == '__main__':
    main()
