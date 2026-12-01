"""Compare the Arduino detector header against the project's frozen Python model."""
import argparse
import io
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
from scipy.signal import resample_poly

SKETCH = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path, help='Root of the BME 462 workspace')
    parser.add_argument('--compiler', default='c++')
    parser.add_argument('--tusz-dir', type=Path, help='Optional approved clinical example')
    args = parser.parse_args()
    root = args.project.resolve()
    study_dir = root/'analysis/detector/montage_study'
    sys.path.insert(0, str(study_dir))
    from study import PAIRS, common_reference_channels, load_adc
    from verify import freeze, replay_input
    from replay_harness import EDFSource

    inputs = []
    path = root/'data/generated/generated_signal.npz'
    with np.load(path) as z:
        generated = resample_poly(z['signal_volts'][0], 125, 128)
        assert int(z['fs']) == 256
    inputs.append(('generated 250 Hz', generated*1e6))
    counts = np.rint(generated*1e6+2048)
    inputs.append(('generated with ADC quantization', counts-2048))
    gap = np.array(generated)*1e6
    gap[3000:3250] = np.nan
    inputs.append(('generated with gap', gap))
    for filename in ('EEG0003', 'EEG0004'):
        counts, _ = load_adc(root/f'data/cap/{filename}.CSV')
        inputs.append((filename, counts-2048))
    if args.tusz_dir is not None:
        edf = next(args.tusz_dir.rglob('aaaaafcf_s009_t009.edf'), None)
        if edf is None:
            parser.error("Clinical example EDF not found")
        for pair in PAIRS:
            channels = common_reference_channels(edf, tuple(pair.split('-')))
            source = EDFSource(edf, channels)
            a, b = source.read(0, source.n_samples)
            from math import gcd
            rate = int(source.fs)
            divisor = gcd(rate, 250)
            inputs.append((f'Temple {pair}, full', resample_poly(a-b, 250//divisor, rate//divisor)*1e6))

    model, threshold = freeze(root/'data/aggregates/frozen_model.json', 'hard-shape')
    with tempfile.TemporaryDirectory() as temp:
        runner = Path(temp)/'replay'
        subprocess.run([args.compiler, '-std=c++17', '-O2', '-ffp-contract=off',
                        '-Wall','-Wextra','-Werror', f'-I{SKETCH}',
                        str(Path(__file__).parent/'replay_model.cpp'),
                        '-o', str(runner)], check=True)

        def run(x, *command):
            source = io.StringIO()
            np.savetxt(source, x, fmt='%.12g')
            text = subprocess.run([runner,*map(str,command)], input=source.getvalue(),
                                  text=True, capture_output=True, check=True).stdout
            return np.loadtxt(io.StringIO(text), delimiter=',', skiprows=1)

        for name,x in inputs:
            measured = run(x)
            r, score, active, intervals = replay_input(x,250,model,threshold,name,'bench')
            np.testing.assert_array_equal(measured[:,0], np.rint(r['t']*250))
            np.testing.assert_array_equal(measured[:,1], r['valid'])
            error = np.abs(measured[:,2] - score)[r['valid']]
            # The float implementation may choose a neighboring peak only at a
            # ranking tie. Verify alert decisions separately on the primary fixtures.
            reference_starts = [a for a,_ in intervals]
            starts = list(measured[measured[:,4]==1,0]/250)
            if name.startswith('Temple'):
                selected = lambda times: [t for t in times if 932.2155 <= t < 936.2928]
                assert selected(starts) and selected(starts) == selected(reference_starts), name
            np.testing.assert_array_equal(measured[:,3],active)
            assert starts == reference_starts, name
            print(f'{name}: exact decision states; C++ {len(starts)} alerts, Python {len(reference_starts)}; '
                  f'score error p99 {np.quantile(error,0.99):.6g}, max {error.max():.6g}')
        blocked = run(inputs[0][1],10*250,17*250)
        assert list(blocked[blocked[:,4]==1,0]/250) == [36.376]
        print('Motion gate blocks the first generated burst and allows the second.')


if __name__ == '__main__':
    main()
