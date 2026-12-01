"""Compare scale-invariant EEG detectors by participant on the frozen replay corpus."""
from concurrent.futures import ProcessPoolExecutor
import argparse
import json
from pathlib import Path
import sys

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

from features import WINDOW, STEP, extract, design

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'holdout'))
from replay_tusz import MONTAGES, classify, common_reference_channels, read_reference, write_csv
from detector import load_adc
from replay_harness import EDFSource

PAIRS = ('FP1-FP2', 'FP2-T4')
MODES = ('shape', 'adaptive', 'hard-shape')
THRESHOLDS = np.arange(0.40, 0.991, 0.025)


def encode(name, subject, pair, values, fs, absence, seizures):
    t, valid, raw, past = extract(values, fs)
    return dict(name=name, subject=subject, pair=pair, t=t, duration=len(values)/fs,
                valid=valid, raw=raw, past=past, absence=absence, seizures=seizures)


def clinical(job):
    root, row = job
    name = row['path']
    path = root / name
    # Group by participant, not by recording or electrode pair. Both montages
    # from a participant must remain together in each fold.
    subject = Path(name).parts[2]
    records = []
    for pair in PAIRS:
        channels = common_reference_channels(path, MONTAGES[pair])
        source = EDFSource(path, channels)
        x, y = source.read(0, source.n_samples)
        absence, seizures = read_reference(path, source.n_samples/source.fs, row['cohort'])
        records.append(encode(name, subject, pair, x-y, source.fs, absence, seizures))
    return records


def sample(records, mode, preliminary=None):
    """Use both pairs for fitting. Weight each contributing participant equally per class."""
    xs, ys, groups = [], [], []
    for r in records:
        times = r['t']
        usable = r['valid'].copy()
        label = np.zeros(len(times), dtype=bool)
        for start, end in r['seizures']:
            usable &= (times <= start) | (times >= end + WINDOW)
        for start, end in r['absence']:
            label |= (times >= start + 0.625) & (times < end)
        ii = np.flatnonzero(r['valid'] & label)[::2]
        background = np.flatnonzero(usable & ~label)
        jj = background[::12]
        if preliminary is not None and len(background):
            # Enrich for plausible lookalikes without letting one burst dominate.
            scores = predict(r, preliminary)
            block = background // 24
            _, left = np.unique(block, return_index=True)
            chunks = np.split(background, left[1:])
            winners = np.array([part[np.argmax(scores[part])] for part in chunks])
            hard = winners[scores[winners] >= 0.70]
            jj = np.r_[jj, np.repeat(hard, 5)]
        idx = np.r_[ii, jj]
        xs.append(design(r['raw'][idx], r['past'][idx], mode))
        ys.append(label[idx])
        groups.extend([r['subject']] * len(idx))
    y = np.concatenate(ys).astype(float)
    groups = np.asarray(groups)
    weights = np.zeros(len(y))
    for target in (0, 1):
        for group in np.unique(groups[y == target]):
            mask = (groups == group) & (y == target)
            weights[mask] = 1 / mask.sum()
        weights[y == target] *= 0.5 / weights[y == target].sum()
    return np.concatenate(xs), y, weights


def transform(x, center, scale):
    # Standardized linear and squared terms share one fixed logistic model.
    # Clipping limits how far unusually large features can drive the score.
    x = np.clip((x - center) / scale, -6, 6)
    return np.column_stack((np.ones(len(x)), x, x ** 2))


def fit(records, mode):
    preliminary = fit(records, 'shape') if mode == 'hard-shape' else None
    x, y, weight = sample(records, mode, preliminary)
    center = np.median(x, axis=0)
    scale = np.maximum(np.std(x, axis=0), 0.025)
    X = transform(x, center, scale)

    def objective(beta):
        logits = X @ beta
        penalty = 0.018
        residual = weight * (expit(logits) - y)
        loss = weight @ (np.logaddexp(0, logits) - y * logits)
        return (loss + penalty * (beta[1:] @ beta[1:]) / 2,
                X.T @ residual + penalty * np.r_[0., beta[1:]])

    result = minimize(objective, np.zeros(X.shape[1]), jac=True, method='L-BFGS-B')
    if not result.success:
        raise RuntimeError(result.message)
    return {'mode': mode, 'center': center.tolist(), 'scale': scale.tolist(),
            'coefficients': result.x.tolist()}


def predict(r, model):
    x = design(r['raw'], r['past'], model['mode'])
    probabilities = expit(transform(x, model['center'], model['scale']) @ model['coefficients'])
    # Require energy at the candidate fundamental as well as in its harmonics.
    # Otherwise a strong unrelated tone can be interpreted as a second harmonic.
    fundamental_present = r['raw'][:, 2] >= 0.13
    harmonics_present = (r['raw'][:, 3] + r['raw'][:, 4]) >= 0.045
    return np.where(fundamental_present & harmonics_present, probabilities, 0)


def spans(mask):
    change = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    return zip(change[::2], change[1::2])


def alerts(r, p, threshold):
    t = r['t']
    stops = np.r_[t, r['duration']]
    # Rising edges need three positive windows, falling edges eight negative
    # windows. Invalid data clears an active alert immediately.
    high = r['valid'] & (p >= threshold)
    opens = [(a+2, True) for a,b in spans(high) if b-a >= 3]
    low = r['valid'] & ~high
    closes = [(a+7, False) for a,b in spans(low) if b-a >= 8]
    resets = [(a, False) for a,_ in spans(~r['valid'])]
    result, start = [], None
    for index, is_open in sorted(opens + closes + resets):
        if is_open and start is None:
            start = float(t[index])
        elif not is_open and start is not None:
            result.append((start, float(t[index])))
            start = None
    if start is not None and start < stops[-1]:
        result.append((start, float(stops[-1])))
    return result


def score_record(r, p, threshold):
    a = alerts(r, p, threshold)
    t = r['t']
    stops = np.r_[t[1:], r['duration']]
    valid = [(float(t[i]), float(stops[j-1])) for i,j in spans(r['valid'])]
    events, episodes = classify(r['absence'], r['seizures'], valid, a)
    # False alerts are normalized by valid background hours, with labeled
    # seizure time excluded from the denominator.
    elapsed = (stops-t)*r['valid']
    for start, end in r['seizures']:
        elapsed -= np.maximum(0, np.minimum(stops, end)-np.maximum(t, start))*r['valid']
    return {'subject': r['subject'], 'pair': r['pair'], 'name': r['name'],
            'events': events, 'episodes': episodes, 'hours': float(elapsed.sum()/3600)}


def summary(rows, pair):
    rr = [r for r in rows if r['pair'] == pair]
    events = [e for r in rr for e in r['events']]
    delays = [e['delay_s'] for e in events if e['delay_s'] is not None]
    fa = sum(a['classification'] == 'false_alert' for r in rr for a in r['episodes'])
    hours = sum(r['hours'] for r in rr)
    subjects = {}
    for r in rr:
        subjects.setdefault(r['subject'], []).extend(r['events'])
    rates = [sum(e['delay_s'] is not None for e in ev)/len(ev) for ev in subjects.values() if ev]
    return {'pair': pair, 'hits': len(delays), 'events': len(events), 'valid_background_hours': hours,
            'false_alerts': fa, 'false_per_hour': fa/hours if hours else None,
            'median_delay_s': float(np.median(delays)) if delays else None,
            'p90_delay_s': float(np.percentile(delays, 90)) if delays else None,
            'participant_mean_sensitivity': float(np.mean(rates)) if rates else None}


def group_folds(records, folds):
    """Balance positive and background participants, then assign without overlap."""
    event_count = {r['subject']: 0 for r in records}
    for r in records:
        if r['pair'] == PAIRS[0]:
            event_count[r['subject']] += len(r['absence'])
    positives = sorted((s for s,n in event_count.items() if n),
                       key=lambda s: (-event_count[s], s))
    negatives = sorted(s for s,n in event_count.items() if not n)
    return [{*positives[i::folds], *negatives[i::folds]} for i in range(folds)]


def oof(records, mode, folds=4):
    result = []
    for subjects in group_folds(records, folds):
        fit_rows = [r for r in records if r['subject'] not in subjects]
        model = fit(fit_rows, mode)
        result.extend((r,predict(r,model)) for r in records if r['subject'] in subjects)
    return result


def choose(predictions, controls):
    """Use development-only predictions and the two required fixture outcomes."""
    out = []
    for threshold in THRESHOLDS:
        controls_ok = all(len(alerts(r,p,threshold)) == expected
                          and all(any(a <= start < b for start,_ in alerts(r,p,threshold))
                                  for a,b in r['absence']) for r,p,expected in controls)
        rows = [score_record(r,p,threshold) for r,p in predictions]
        m = [summary(rows,pair) for pair in PAIRS]
        # Maximize the weaker montage first. Favor low nuisance rates and
        # reject high-alert configurations on the development data.
        sensitivity = min(s['participant_mean_sensitivity'] for s in m)
        nuisance = max(s['false_per_hour'] for s in m)
        out.append((threshold, controls_ok, sensitivity, nuisance, m))
    ok = [v for v in out if v[1]]
    if not ok:
        return None, out
    feasible = [v for v in ok if v[3] <= 2]
    selected = max(feasible or ok, key=lambda v: (bool(feasible),
                   v[2] - (0.025 if feasible else 0.20) * v[3],
                   -v[3], v[0]))
    return round(float(selected[0]), 3), out


def load_controls(root):
    fn = root / 'data/generated/generated_signal.npz'
    with np.load(fn) as z:
        ev = z['events'].tolist()
        generated = encode('generated', 'generated', 'synthetic', z['signal_volts'][0],
                           int(z['fs']), ev, ev)
    controls = [(generated, 2)]
    folder = root/'data/cap'
    for name in ('EEG0003', 'EEG0004'):
        x,_ = load_adc(folder/f'{name}.CSV')
        controls.append((encode(name, name, 'cap', (x-2048)*1e-6, 250, [], []), 0))
    return controls


def load_clinical(data_dir, workers):
    rows = json.loads((HERE.parent/'holdout/cohort.json').read_text())['recordings']
    task = [(data_dir, row) for row in rows]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return [record for result in pool.map(clinical, task) for record in result]


def nested_evaluation(records, controls, mode):
    """Hold out participants from both fitting and threshold selection."""
    scored, manifest = [], []
    for held_out in group_folds(records, 5):
        train = [r for r in records if r['subject'] not in held_out]
        model = fit(train, mode)
        fixture = [(r, predict(r, model), expected) for r, expected in controls]
        # Threshold selection sees only inner-fold predictions from the outer
        # training participants and the fixed bench controls.
        threshold, _ = choose(oof(train, mode, folds=3), fixture)
        if threshold is None:
            raise RuntimeError('No threshold passed the bench regression checks in a fold')
        scored.extend(score_record(r, predict(r, model), threshold)
                      for r in records if r['subject'] in held_out)
        manifest.append({'held_out_subjects': sorted(held_out), 'threshold': threshold})
        print('Nested fold complete', len(manifest), 'threshold', threshold, flush=True)
    return scored, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=HERE.parents[2])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--tusz-dir', type=Path, help='TUSZ v2.0.6 folder containing edf/')
    parser.add_argument('--nested', action='store_true', help='Also evaluate hard-shape in nested group folds')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    records = load_clinical(args.tusz_dir or args.root/'data/clinical/tusz_v2.0.6', args.workers)
    print(f'Features extracted for {len(records)} clinical streams', flush=True)
    controls = load_controls(args.root)
    development = [r for r in records if '/eval/' not in r['name']]
    evaluation = [r for r in records if '/eval/' in r['name']]
    if {r['subject'] for r in development} & {r['subject'] for r in evaluation}:
        raise RuntimeError('Participant overlap across official split')
    output = {}
    for mode in MODES:
        model = fit(development, mode)
        crossfit = oof(development, mode)
        fixture = [(r,predict(r,model),expected) for r,expected in controls]
        threshold, sweep = choose(crossfit, fixture)
        details = {'development_search': [dict(threshold=float(t), controls_pass=ok,
                    worst_subject_mean=sens, worst_false_per_hour=fa, by_pair=m)
                    for t,ok,sens,fa,m in sweep],
                   'control_max_scores': {r['name']:float(np.max(p[r['valid']]))
                                          for r,p,_ in fixture}}
        if threshold is not None:
            dev = [score_record(r,p,threshold) for r,p in crossfit]
            ev = [score_record(r,predict(r,model),threshold) for r in evaluation]
            details.update(threshold=threshold, model=model,
                           development=[summary(dev,pair) for pair in PAIRS],
                           evaluation=[summary(ev,pair) for pair in PAIRS],
                           controls=[dict(name=r['name'], duration_s=r['duration'],
                                          alerts=alerts(r,p,threshold)) for r,p,_ in fixture])
            for split, scored in [('development',dev), ('evaluation',ev)]:
                write_csv(args.output/f'{mode}-{split}-events.csv', [
                    {**e,'subject':r['subject'],'pair':r['pair'],'file':r['name']}
                    for r in scored for e in r['events']])
        print(mode, json.dumps({k:v for k,v in details.items() if k not in ('development_search','model')}), flush=True)
        output[mode] = details
    (args.output/'summary.json').write_text(json.dumps(output,indent=2)+'\n')
    if args.nested:
        scores, manifest = nested_evaluation(records, controls, 'hard-shape')
        result = dict(by_pair=[summary(scores, pair) for pair in PAIRS], folds=manifest)
        (args.output/'nested.json').write_text(json.dumps(result, indent=2)+'\n')
        write_csv(args.output/'nested-events.csv', [
            {**e, 'subject': r['subject'], 'pair': r['pair'], 'file': r['name']}
            for r in scores for e in r['events']])
        print('Nested:', json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
