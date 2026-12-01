"""Regenerate the 250 Hz Arduino constants from the frozen Python model."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.signal import butter


def float_array(name, values):
    values = np.asarray(values).ravel()
    rows = (', '.join(f'{v:.11e}f' for v in values[i:i + 6])
            for i in range(0, len(values), 6))
    return f'constexpr float {name}[] = {{\n' + ''.join(f'    {row},\n' for row in rows) + '};\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    entry = json.loads(args.summary.read_text())['hard-shape']
    model = entry['model']
    angles = np.arange(128) * (-2 * np.pi / 256)
    sos = butter(3, [.85, 27], fs=250, btype='bandpass', output='sos')
    text = '#pragma once\n// Generated from data/aggregates/frozen_model.json (hard-shape), features.py.\nnamespace ModelConstants {\n'
    for name, values in [('sos', sos[:, [0,1,2,4,5]]), ('center', model['center']),
                         ('scale', model['scale']), ('coefficients', model['coefficients']),
                         ('taper', np.hanning(96)), ('wr', np.cos(angles)), ('wi', np.sin(angles))]:
        text += float_array(name, values)
    offsets = np.rint(np.arange(1, 97) * 250 / 64).astype(int)[::-1]
    lags = np.rint(64 / (np.arange(10, 22) * .25)).astype(int)
    for name, values in [('offsets', offsets), ('lags', lags)]:
        text += 'constexpr unsigned ' + name + '[] = {' + ', '.join(map(str, values)) + '};\n'
    text += f'constexpr float alertThreshold = {entry["threshold"]:.3g}f;\n}}\n'
    args.output.write_text(text)


if __name__ == '__main__':
    main()
