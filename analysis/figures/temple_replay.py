from pathlib import Path
import os
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.animation import FFMpegWriter

root = Path(__file__).resolve().parents[2]
study = root / 'analysis/detector/montage_study'
sys.path.insert(0, str(study))
from build_replay import TEMPLE_START, TEMPLE_STOP, TEMPLE_EVENT
from study import common_reference_channels, load_adc
from verify import freeze, replay_input
from replay_harness import EDFSource

out = root / "build" / "figures"
out.mkdir(parents=True, exist_ok=True)
media = out
model, threshold = freeze(root / 'data/aggregates/frozen_model.json', 'hard-shape')
path = next(Path(os.environ.get('TUSZ_DIR', root/'data/clinical/tusz_v2.0.6')).rglob('aaaaafcf_s009_t009.edf'))
eeg = EDFSource(path, common_reference_channels(path, ('FP2', 'T4')))
a, b = eeg.read(0, eeg.n_samples)
r, _, _, alerts = replay_input(a-b, eeg.fs, model, threshold, 'Temple', 'FP2-T4')
lo, hi = TEMPLE_START, TEMPLE_STOP
clinical_alerts = [(start-lo, min(stop, hi)-lo) for start, stop in alerts if lo <= start < hi]
event = np.array(TEMPLE_EVENT)-lo
assert len(clinical_alerts) == 1
assert abs(clinical_alerts[0][0]-event[0]-2.9095) < 1e-6
clinical_signal = (a-b)[round(lo*eeg.fs):round(hi*eeg.fs)] * 1e6
assert r['valid'][(r['t'] >= lo) & (r['t'] < hi)].all()

bg, ink, red, muted, green = '#F5EEE4', '#251D18', '#82382D', '#67584D', '#485B50'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':13,'text.color':ink,
    'axes.labelcolor':ink,'xtick.color':muted,'ytick.color':muted,'axes.edgecolor':'#B7A598',
    'axes.facecolor':bg,'figure.facecolor':bg,'savefig.facecolor':bg,
    'axes.spines.top':False,'axes.spines.right':False})
def plot():
    clinical = True
    fig, axes = plt.subplots(3 if not clinical else 2, 1, sharex=True, figsize=(10,5.625),
                             gridspec_kw={'height_ratios':[2,2,1.0] if not clinical else [3.2,1.1]})
    fig.subplots_adjust(left=.13,right=.968,top=.80,bottom=.155,hspace=.22)
    stop = hi-lo if clinical else 10
    waveforms = [('Fp2–T8 · raw EEG',clinical_signal)] if clinical else controls
    fs = eeg.fs if clinical else 250
    layers = []
    header = 'RAW EEG  /  FOREHEAD TO TEMPLE' if clinical else 'RAW ADC  /  OUR PROTOTYPE'
    fig.text(.032,.941,header,color=red,fontsize=12,fontweight='bold',va='top')
    note = 'Shaded region = clinical seizure label' if clinical else 'Two separate excerpts, aligned at 0 seconds'
    fig.text(.032,.877,note,color=muted,fontsize=12,va='top')
    status = fig.text(.968,.941,'',ha='right',va='top',color=green,fontsize=13,fontweight='bold')
    if not clinical:
        mins, maxes = zip(*[(np.min(x),np.max(x)) for _,x in controls])
        cap_lim = (min(mins)-8,max(maxes)+8)
    for ax,(name,x) in zip(axes,waveforms):
        tt = np.arange(len(x))/fs
        ax.plot(tt,x,color=green,lw=.66,alpha=.19)
        line, = ax.plot([],[],color=green,lw=.90)
        layers.append((line,tt,x))
        ax.set_ylabel('µV' if clinical else 'Counts')
        ax.set_ylim(*(tuple(np.array([np.min(x),np.max(x)])+[ -15, 15]) if clinical else cap_lim))
        ax.yaxis.set_major_locator(plt.MaxNLocator(4))
        if not clinical:
            ax.text(.012,.93,name,transform=ax.transAxes,va='top',fontweight='bold',fontsize=10,
                    bbox=dict(facecolor=bg,edgecolor='none',pad=2))
        ax.grid(axis='y',alpha=.20)
        ax.tick_params(bottom=False)
    gate = axes[-1]
    gate.grid(axis='y',alpha=.20)
    gate.set_ylim(-.3,1.28)
    gate.set_yticks([0,1],['OFF','ON'])
    gate.set_ylabel('Alert')
    gate.set_xlabel('Excerpt time (seconds)')
    gate.set_xlim(0,stop)
    gate.set_xticks(np.arange(0,stop+.01,2))
    episodes = clinical_alerts if clinical else []
    switch_t, switch_y = [0.], [0]
    for start,end in episodes:
        switch_t.extend([start,start,end,end])
        switch_y.extend([0,1,1,0])
    switch_t.append(stop)
    switch_y.append(0 if not episodes or episodes[-1][1]<stop else 1)
    gate_line, = gate.plot([],[],color=red,lw=2.6)
    cursors = [ax.axvline(0,color=ink,alpha=.52,lw=1) for ax in axes]
    if clinical:
        for ax in axes:
            ax.axvspan(*event,color=red,alpha=.12,lw=0)
    def update(time):
        for line,tt,x in layers:
            end = np.searchsorted(tt,time,'right')
            line.set_data(tt[:end],x[:end])
        end = np.searchsorted(switch_t,time,'right')
        gate_line.set_data(switch_t[:end]+[time],switch_y[:end]+[switch_y[end-1]])
        for cursor in cursors:
            cursor.set_xdata([time,time])
        hit = sum(start<=time for start,_ in episodes)
        status.set_text(f'{hit} alert'+('' if hit==1 else 's'))
        status.set_color(red if hit else green)
    file = 'temple-raw' if clinical else 'cap-raw'
    update(stop)
    for cursor in cursors:
        cursor.set_visible(False)
    fig.savefig(out / f'{file}.png',dpi=150)
    if "--videos" not in sys.argv:
        plt.close(fig)
        return
    for cursor in cursors:
        cursor.set_visible(True)
    filename = 'Temple-forehead-to-temple-replay.mp4' if clinical else 'Cap-still-and-blink-replay.mp4'
    writer = FFMpegWriter(fps=16, codec='libx264',
        extra_args=['-crf','21','-preset','fast','-pix_fmt','yuv420p','-movflags','+faststart'])
    with writer.saving(fig,str(media / filename),128):
        for t in np.r_[np.repeat(0.,8),np.linspace(0,stop,132 if clinical else 110),np.repeat(stop,24)]:
            update(t)
            writer.grab_frame()
    plt.close(fig)
    print(filename,flush=True)
plot()
