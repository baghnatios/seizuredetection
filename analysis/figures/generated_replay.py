"""Render the scripted 60-second fixture and its frozen detector output."""
from pathlib import Path
import json
import sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.animation import FFMpegWriter

root=Path(__file__).resolve().parents[2]
out=root / "build" / "figures"
out.mkdir(parents=True, exist_ok=True)
study=root/'analysis/detector/montage_study'
sys.path.insert(0,str(study))
from verify import freeze, replay_input
model,thr=freeze(root/'data/aggregates/frozen_model.json','hard-shape')
bg='#f5eee4'; ink='#251d18'; red='#82382d'; rule='#b7a598'; green='#485b50'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':13,'text.color':ink,
    'axes.labelcolor':ink,'xtick.color':ink,'ytick.color':ink,'axes.edgecolor':rule,
    'axes.facecolor':bg,'figure.facecolor':bg,'savefig.facecolor':bg,
    'axes.spines.top':False,'axes.spines.right':False})

source=root/'data/generated/generated_signal.npz'
with np.load(source) as f:
    x=f['signal_volts'][0]; fs=int(f['fs']); events=f['events'].tolist()
r,p,on,alerts=replay_input(x,fs,model,thr,'gen','gen')
t=np.arange(len(x))/fs

def synthetic():
    fig,(ax,al)=plt.subplots(2,1,figsize=(8.9,5.00625),height_ratios=(3,1.25),sharex=True)
    fig.subplots_adjust(top=.83,left=.13,right=.96,bottom=.15,hspace=.18)
    waveform,=ax.plot([],[],color=green,lw=1.15)
    for a,b in events:
        ax.axvspan(a,b,color=red,alpha=.095); al.axvspan(a,b,color=red,alpha=.095)
    ax.set_xlim(0,46); ax.set_ylim(-150,330); ax.set_yticks([-100,0,100,200,300])
    ax.set_ylabel('EEG (µV)')
    ax.grid(axis='y',alpha=.23)
    ax.tick_params(bottom=False)
    al.set_ylim(-.2,1.25); al.set_yticks([0,1],['Off','On'])
    al.set_xlabel('Replay time (seconds)')
    for a,b in alerts:
        al.axvline(a,color=red,alpha=.5,ls='--',lw=1.1)
    ax.text(13,292,'Event 1',ha='center',color=red,fontweight='bold')
    ax.text(39,292,'Event 2',ha='center',color=red,fontweight='bold')
    alert,=al.step([],[],color=red,lw=2.2,where='post')
    cursorA=ax.axvline(0,color=ink,lw=.8,alpha=.45)
    cursorB=al.axvline(0,color=ink,lw=.8,alpha=.45)
    fig.text(.13,.938,'Generated EEG',fontfamily='DejaVu Serif',fontsize=23,color=ink,va='top')
    status=fig.text(.96,.920,'',ha='right',va='top',fontsize=12,color=red,fontweight='bold')
    # Reveal only the data available at the animation cursor. The detector
    # scores and state come from the same causal replay used for the checks.
    def update(position):
        ii=t<=position
        jj=r['t']<=position
        waveform.set_data(t[ii],1e6*x[ii])
        alert.set_data(r['t'][jj],on[jj].astype(int))
        cursorA.set_xdata([position]*2);cursorB.set_xdata([position]*2)
        hits=sum(a<=position for a,b in alerts)
        status.set_text(f'{hits} / 2 alerts')
    update(46)
    cursorA.set_visible(False);cursorB.set_visible(False)
    fig.savefig(out/'generated.png',dpi=165)
    if '--videos' not in sys.argv:
        plt.close(fig)
        return
    cursorA.set_visible(True);cursorB.set_visible(True)
    writer=FFMpegWriter(fps=18,codec='libx264',extra_args=['-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2','-pix_fmt','yuv420p','-movflags','+faststart'])
    with writer.saving(fig,str(out/'Generated-EEG-replay.mp4'),128):
        for position in np.r_[np.linspace(0,46,194),np.repeat(46.,20)]:
            update(position)
            writer.grab_frame()
    plt.close(fig)

def timing():
    # The timing chart uses approved aggregate replay metadata. The raw
    # clinical waveform is available through the separate optional path.
    timing = json.loads((root/'data/aggregates/clinical_results.json').read_text())['temple_example']
    a, b = timing['onset_in_clip_s'], timing['end_in_clip_s']
    fig,ax=plt.subplots(figsize=(8,3.6))
    fig.subplots_adjust(left=.17,right=.95,bottom=.2,top=.84)
    ax.axvspan(a,b,color=red,alpha=.12)
    ax.text((a+b)/2,2.21,'Labeled absence',ha='center',color=red)
    for i, delay in enumerate(timing['onset_to_alert_s'].values()):
        yy = 1.75-i
        ax.hlines(yy,0,13,color=rule,lw=1)
        ax.scatter([a+delay],[yy],s=46,color=red,zorder=5)
        ax.text(a+delay+.15,yy+.15,f'{delay:.2f} s after onset',fontsize=10,color=red)
    ax.set(xlim=(0,13),ylim=(.22,2.3),yticks=[.75,1.75],yticklabels=['Fp2–T8','Fp1–Fp2'],
           xticks=np.arange(0,14,2),xlabel='Seconds into the replay clip')
    ax.spines['left'].set_visible(False)
    ax.tick_params(axis='y',length=0)
    fig.savefig(out/'temple-timing.png',dpi=168)
    plt.close(fig)

if __name__=='__main__':
    timing()
    synthetic()
