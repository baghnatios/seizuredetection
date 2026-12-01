"""Score the two full cap controls independently and display fixed excerpts."""
from pathlib import Path
import sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.animation import FFMpegWriter

root = Path(__file__).resolve().parents[2]
study = root / 'analysis/detector/montage_study'
sys.path.insert(0, str(study))
from study import load_adc
from verify import freeze, replay_input

out = root / "build" / "figures"
out.mkdir(parents=True, exist_ok=True)
media = out
model, threshold = freeze(root / 'data/aggregates/frozen_model.json', 'hard-shape')
clips = []
for file, label, start in [
    ('EEG0003', 'Sitting still', 8),
    ('EEG0004', 'Deliberate blinking', 18),
]:
    # Replay the full file before slicing it for display. This keeps warm-up
    # and the original decision history in both displayed recordings.
    adc, _ = load_adc(root / f'data/cap/{file}.CSV')
    run, _, _, episodes = replay_input(adc-2048, 250, model, threshold, file, 'cap')
    assert not episodes, (file, episodes)
    clip = adc[250*start:250*(start+10)]
    assert len(clip) == 2500
    window = (run['t'] >= start) & (run['t'] < start+10)
    assert window.any() and run['valid'][window].all()
    clips.append((label, clip, len(episodes)))
    print(label, len(episodes), 'alerts in separate full-file replay', flush=True)

paper, ink, red, muted, green, grid = '#F5EEE4','#251D18','#82382D','#67584D','#485B50','#B7A598'
plt.rcParams.update({
    'font.family':'DejaVu Sans','font.size':12,'text.color':ink,
    'axes.labelcolor':ink,'xtick.color':muted,'ytick.color':muted,'axes.edgecolor':grid,
    'axes.facecolor':paper,'figure.facecolor':paper,'savefig.facecolor':paper,
    'axes.spines.top':False,'axes.spines.right':False,
})
fig, axes = plt.subplots(2, 2, figsize=(10,5.625),
                         gridspec_kw={'height_ratios':[3,1]})
fig.subplots_adjust(left=.084,right=.978,top=.763,bottom=.18,wspace=.27,hspace=.30)
fig.text(.033,.951,'RAW ADC AND DETECTOR OUTPUT', fontsize=12, fontweight='bold',color=red,va='top')
subtitle = fig.text(.033,.899,'Two separate recordings and detector runs',fontsize=12,color=muted,va='top')
tt = np.arange(2500)/250
panels = []
for i, (label, clip, count) in enumerate(clips):
    wave, state = axes[:,i]
    wave.plot(tt,clip,color=green,lw=.7,alpha=.21)
    trace, = wave.plot([],[],color=green,lw=1)
    wave.set_title(label,fontsize=13,fontweight='bold',loc='left',pad=10)
    wave.set_ylim(840,2550)
    wave.set_yticks([1000,1500,2000,2500])
    wave.set_ylabel('Counts',labelpad=3)
    wave.tick_params(axis='x',bottom=False,labelbottom=False)
    wave.grid(axis='y',alpha=.25)
    state.set_ylabel('Alert',labelpad=3)
    state.set_ylim(-.30,1.23)
    state.set_yticks([0,1],['OFF','ON'])
    state.set_xlabel('Seconds into excerpt',labelpad=5)
    state.grid(axis='y',alpha=.22)
    for ax in (wave,state):
        ax.set_xlim(0,10)
        ax.set_xticks(np.arange(0,11,2))
    alert, = state.plot([],[],color=red,lw=2.5)
    cursors = [ax.axvline(0,color=ink,alpha=.54,lw=1) for ax in (wave,state)]
    status = fig.text(wave.get_position().x1,.808,'',fontsize=11,color=green,ha='right',fontweight='bold')
    panels.append((clip,trace,alert,cursors,status,count))

def show(i, position, playing):
    clip, trace, alert, cursors, status, count = panels[i]
    visible = position is not None
    if visible:
        j = np.searchsorted(tt,position,'right')
        trace.set_data(tt[:j],clip[:j])
        alert.set_data([0,position],[0,0])
    trace.set_visible(visible)
    alert.set_visible(visible)
    for c in cursors:
        c.set_visible(playing)
        if playing:
            c.set_xdata([position,position])
    status.set_text(f'{count} alerts' if visible else 'Waiting to replay')
    status.set_color(green if visible else muted)

show(0,10,False)
show(1,10,False)
fig.savefig(out / 'cap-raw-separate.png',dpi=150)
if '--videos' in sys.argv:
    subtitle.set_text('Independent runs · left plays first, then right')
    writer = FFMpegWriter(fps=18,codec='libx264',extra_args=['-crf','21','-preset','fast','-pix_fmt','yuv420p','-movflags','+faststart'])
    with writer.saving(fig,str(media / 'Cap-two-independent-replays.mp4'),128):
        for pos in np.linspace(0,10,68):
            show(0,pos,True)
            show(1,None,False)
            writer.grab_frame()
        for pos in np.linspace(0,10,68):
            show(0,10,False)
            show(1,pos,True)
            writer.grab_frame()
        show(1,10,False)
        for _ in range(28):
            writer.grab_frame()
