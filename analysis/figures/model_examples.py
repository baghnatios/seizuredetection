"""Crop the original synthetic trace for the cover and model slide."""
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
root=Path(__file__).resolve().parents[2]
out=root / "build" / "figures"
out.mkdir(parents=True, exist_ok=True)
with np.load(root/'data/generated/generated_signal.npz') as f:
    x=f['signal_volts'][0]*1e6
    fs=int(f['fs'])
t=np.arange(len(x))/fs
def trace(name,face,ink,muted,size,lo,hi,axis_label):
    fig,ax=plt.subplots(figsize=size,facecolor=face)
    ax.set_facecolor(face)
    fig.subplots_adjust(left=.105,right=.925,top=.80 if size[1]<3 else .83,bottom=.29 if size[1]<3 else .19)
    pick=(t>=lo)&(t<=hi)
    ax.axhline(0,color=muted,alpha=.53,lw=.7)
    ax.plot(t[pick]-lo,x[pick],color=ink,lw=1.85)
    ax.set(xlim=(0,hi-lo),ylim=(-140,365))
    ax.set_yticks([])
    ax.set_xticks(np.arange(0,hi-lo+0.05,.5 if hi-lo<2 else 1))
    ax.tick_params(axis='x',colors=muted,labelsize=10,length=3)
    for k,s in ax.spines.items():
        s.set_visible(k=='bottom')
        s.set_color(muted)
    ax.set_title(axis_label,loc='left',color=ink,fontweight='bold',fontsize=15,pad=13)
    ax.set_xlabel('Seconds',color=muted,fontsize=10,labelpad=3 if size[1]<3 else 8)
    fig.savefig(out/name,dpi=175,facecolor=face)
    plt.close(fig)
trace('cover-eeg.png','#702e25','#fff1df','#e3c8b7',(5.1,5.48),10,13,'Generated EEG excerpt')
trace('model-eeg.png','#efe2d2','#82382d','#67584d',(9.9,2.0),11,12.5,'Generated spike-and-wave example')
