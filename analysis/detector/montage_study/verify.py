"""Replay one frozen study rule on original files and check external/bench results."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path
import sys

import numpy as np
from scipy.signal import resample_poly

from study import HERE, PAIRS, WINDOW, alerts, encode, load_adc, predict, summary, write_csv
from replay_harness import EDFSource

sys.path.insert(0, str(HERE.parent / 'latka_replay'))
from replay_latka import channel_name, marker_matches, read_metadata


def freeze(summary_path, mode):
    data = json.loads(summary_path.read_text())[mode]
    return data['model'], data['threshold']


def replay_input(values, fs, model, threshold, name, pair):
    r = encode(name, name, pair, values, fs, [], [])
    p = predict(r, model)
    episodes = alerts(r, p, threshold)
    active = np.zeros(len(r['t']), dtype=bool)
    for start, end in episodes:
        active |= (r['t'] >= start) & (r['t'] < end)
    return r, p, active, episodes


def external(job):
    path, model, threshold = job
    names, all_markers = read_metadata(path)
    markers = [a for a in all_markers if a['text'].casefold().startswith('napad')]
    if any(a['duration_s'] for a in markers):
        raise ValueError('Expected point markers only')
    out = []
    for pair in PAIRS:
        channels = tuple(channel_name(names, ch) for ch in pair.split('-'))
        source = EDFSource(path, channels)
        a,b = source.read(0,source.n_samples)
        r, _, _, episodes = replay_input(a-b, source.fs, model, threshold, path.stem, pair)
        out.append({'name': path.stem, 'pair': pair, 'duration_s': r['duration'],
                    'markers': marker_matches(markers, episodes), 'alert_count':len(episodes)})
    return out


def external_summary(records, pair):
    rows = [r for r in records if r['pair'] == pair]
    markers = [m for r in rows for m in r['markers']]
    offsets = [m['signed_offset_s'] for m in markers if m['signed_offset_s'] is not None]
    return {'pair': pair, 'hours': sum(r['duration_s'] for r in rows)/3600,
            'matches':len(offsets), 'markers':len(markers),
            'within_2s':sum(abs(t) <= 2 for t in offsets),
            'median_offset_s':float(np.median(offsets)) if offsets else None,
            'total_unadjudicated_alerts':sum(r['alert_count'] for r in rows)}


def check_controls(root, model, threshold):
    source = root/'data/generated/generated_signal.npz'
    with np.load(source) as z:
        generated, fs, intervals = z['signal_volts'][0], int(z['fs']), z['events'].tolist()

    def scenario(name, values, rate, events):
        r, _, _, episodes = replay_input(values, rate, model, threshold, name, 'bench')
        valid = float(np.dot(np.diff(np.r_[r['t'],r['duration']]), r['valid']))
        matches = [next((x-start for x,_ in episodes if start <= x < end), None)
                   for start,end in events]
        return {'name':name,'recorded_s':r['duration'],'valid_s':valid,
                'events':len(events),'hits':sum(v is not None for v in matches),
                'out_of_event_alerts':sum(not any(a <= x < b for a,b in events) for x,_ in episodes),
                'delays_s':matches,'onsets_s':[x for x,_ in episodes]}

    rows = [scenario('generated original', generated, fs, intervals)]
    for gain in (.25, .5, 2, 4, -1):
        rows.append(scenario(f'generated global gain {gain}', generated*gain, fs, intervals))
    for rate in (250, 512):
        divisor = math.gcd(rate, fs)
        values = resample_poly(generated, rate//divisor, fs//divisor)
        rows.append(scenario(f'generated replay at {rate} Hz', values, rate, intervals))
    # Weaken the events alone, leaving the regular background unchanged.
    rng = np.random.default_rng(142)
    for factor in (.50,.25,.10):
        weakened = generated.copy()
        for start,end in intervals:
            a,b = round(start*fs),round(end*fs)
            t = np.arange(a,b)/fs
            background = 10e-6*np.sin(2*np.pi*10*t)
            weakened[a:b] = background + factor*(generated[a:b]-background)
            weakened[a:b] += rng.normal(0, 3e-6, b-a)
        rows.append(scenario(f'generated event-only amplitude {factor}',weakened,fs,intervals))

    base = root/'data/cap'
    for name in ('EEG0003','EEG0004'):
        counts,_=load_adc(base/f'{name}.CSV')
        for gain in (.25,.5,1,2,4,-1):
            rows.append(scenario(f'{name} ADC gain {gain}', (counts-2048)*gain*1e-6, 250, []))

    # Prefix predictions must match the same timestamps in the longer recording.
    prefix = generated[:32*fs]
    a, pa, _, _ = replay_input(prefix,fs,model,threshold,'prefix','bench')
    b, pb, _, _ = replay_input(generated,fs,model,threshold,'whole','bench')
    np.testing.assert_array_equal(a['t'],b['t'][:len(pa)])
    np.testing.assert_allclose(pa,pb[:len(pa)],rtol=1e-10,atol=1e-12)
    gap = generated.copy()
    gap[12*fs:13*fs] = np.nan
    r, _, active, _=replay_input(gap,fs,model,threshold,'gap','bench')
    interrupted=(r['t'] > 12)&(r['t'] < 13+WINDOW)
    assert not r['valid'][interrupted].any() and not active[interrupted].any()
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=HERE.parents[2])
    p.add_argument('--study-summary',type=Path,required=True)
    p.add_argument('--mode',default='hard-shape')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--latka-dir', type=Path, help='Directory of separately authorized Łątka EDFs')
    p.add_argument('--adc',nargs='+',type=Path,help='Only replay these RP2040 CSVs')
    args=p.parse_args()
    model,threshold=freeze(args.study_summary,args.mode)
    args.output.mkdir(parents=True,exist_ok=False)
    if args.adc:
        for path in args.adc:
            counts,_=load_adc(path)
            r,p,active,episodes=replay_input((counts-2048)*1e-6,250,model,threshold,path.stem,'cap')
            write_csv(args.output/f'{path.stem}-decisions.csv', [
                {'time_s':t,'valid':int(v),'model_score':s,'alert':int(a)}
                for t,v,s,a in zip(r['t'],r['valid'],p,active)])
            print(path.name,episodes)
        return
    bench=check_controls(args.root,model,threshold)
    result = dict(mode=args.mode, threshold=threshold, bench=bench)
    if args.latka_dir is not None:
        paths = sorted(args.latka_dir.glob('p*.edf'))
        if not paths:
            p.error(f"No p*.edf files found in {args.latka_dir}")
        with ProcessPoolExecutor(max_workers=6) as pool:
            results = pool.map(external, [(path, model, threshold) for path in paths])
            recordings = [row for batch in results for row in batch]
        result['external'] = recordings
        result['external_summary'] = [external_summary(recordings, pair) for pair in PAIRS]
    (args.output/'verification.json').write_text(json.dumps(result,indent=2)+'\n')
    write_csv(args.output/'bench.csv',bench)
    original = bench[0]
    print(f"Scripted replay: {original['hits']}/{original['events']} events, "
          f"{original['out_of_event_alerts']} extra alerts")
    if 'external_summary' in result:
        print(json.dumps(result['external_summary'], indent=2))


if __name__=='__main__':
    main()
