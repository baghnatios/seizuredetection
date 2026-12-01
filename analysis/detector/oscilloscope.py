"""Generate the digital oscilloscope demo and replay it through the absence rule.

Install: pip install numpy scipy PyWavelets matplotlib
Run: python oscilloscope.py                 # creates a separate scope_output folder
     python oscilloscope.py --animate       # optional live-style display after scoring
This is generated spike-wave morphology, not patient EEG or a hardware trial.
"""
from pathlib import Path
import argparse
import json
import numpy as np
from model import AbsenceDetector
from replay_harness import ArraySource, replay, save_run


def generate(fs=256, duration=60, seed=7):
    """Fixed positive controls, sine/spike controls and an artifact. Units: volts."""
    t = np.arange(round(fs * duration)) / fs
    rng = np.random.default_rng(seed)
    signal = 10e-6 * np.sin(2 * np.pi * 10 * t) + rng.normal(0, 3e-6, len(t))
    events = [(10.0, 16.0), (35.0, 43.0)]
    for start, end in events:
        if end > duration:
            raise ValueError('Demo duration must contain both complete bursts')
        active = (t >= start) & (t < end)
        phase = ((t - start) * 3) % 1
        # Two additions preserve the exact original floating-point generator.
        signal += active * (100e-6 * np.exp(-0.5 * ((phase - .12) / .035) ** 2)
                            - 45e-6 * np.exp(-0.5 * ((phase - .50) / .16) ** 2))
    signal += ((t >= 22) & (t < 28)) * 50e-6 * np.sin(2 * np.pi * 3 * t)
    for start, end in events:
        a, b = round(start * fs), round(end * fs)
        phase = ((t[a:b] - start) * 3) % 1
        signal[a:b] += (200e-6 * np.exp(-0.5 * ((phase - .12) / .035) ** 2)
                        - 90e-6 * np.exp(-0.5 * ((phase - .50) / .16) ** 2))
    signal += 100e-6 * np.exp(-0.5 * ((t - 31) / .01) ** 2)
    signal += ((t >= 50) & (t < 54)) * .002 * np.sin(2 * np.pi * 10 * t)
    return ArraySource(signal[None], fs, ['SIMULATED']), events


def plot_scope(source, events, rows, output, animate=False):
    import matplotlib.pyplot as plt
    t = np.arange(source.n_samples) / source.fs
    voltage = source.data[0] * 1e6
    ends = np.array([r['input_end_seconds'] for r in rows])
    alert = np.array([float(r['alarm']) if r['valid'] else np.nan for r in rows])
    fig, axes = plt.subplots(3, 1, figsize=(11, 7), gridspec_kw={'height_ratios': [2, 1, 1]})
    for axis in axes:
        axis.set_facecolor('#071c24')
        axis.grid(color='#31515d', alpha=.6)
    visible = t <= 45
    axes[0].plot(t[visible], voltage[visible], color='#3aeda8', lw=.7)
    axes[0].set(xlim=(0, 45), ylabel='EEG (microvolts)', title='DIGITAL SIMULATION: first 45 seconds')
    for start, end in events:
        axes[0].axvspan(start, end, color='#63b7f2', alpha=.2)
    axes[1].step(ends, alert, where='post', color='#3aeda8')
    axes[1].set(xlim=(0, 60), ylim=(-.1, 1.2), ylabel='Alert', xlabel='Time (seconds)')
    axes[1].axvspan(50, 55.25, color='gray', alpha=.3)
    axes[1].text(49, .5, 'Artifact / invalid', color='white')
    zoom = (t >= 10) & (t <= 12)
    axes[2].plot(t[zoom], voltage[zoom], color='#3aeda8')
    axes[2].set(xlabel='Time (seconds)', ylabel='Microvolts', title='Artificial 3 Hz spike-wave zoom')
    fig.tight_layout()
    fig.savefig(Path(output) / 'oscilloscope.png', dpi=200)
    if animate:
        from matplotlib.animation import FuncAnimation
        cursors = [axis.axvline(0, color='#eeca68') for axis in axes[:2]]

        def update(frame):
            for cursor in cursors:
                cursor.set_xdata([frame / 8, frame / 8])
            return cursors

        # Animation scans the already-computed causal replay; it is not live acquisition.
        animation = FuncAnimation(fig, update, frames=480, interval=125, blit=True, repeat=False)
        plt.show()
    else:
        plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('scope_output'))
    parser.add_argument('--animate', action='store_true')
    args = parser.parse_args()
    source, events = generate()
    detector = AbsenceDetector()
    rows = list(replay(source, detector))
    metrics = save_run(rows, events, 60, detector.step_seconds, args.output)
    np.savez_compressed(args.output / 'generated_signal.npz', signal_volts=source.data,
                        fs=source.fs, events=np.array(events))
    plot_scope(source, events, rows, args.output, args.animate)
    print(json.dumps(metrics, indent=2))
