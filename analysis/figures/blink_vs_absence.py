"""Compare the exact detector windows shown on the blink-versus-seizure slide."""
from pathlib import Path
import numpy as np
from matplotlib import pyplot as plt, ticker
from eeg_windows import b, s, FREQS, TAPER, _features

cream = '#F5EEE4'
ink = '#251D18'
muted = '#655852'
rust = '#82382D'
teal = '#276866'
grid = '#D9CBBE'
plt.rcParams.update({'font.family':'sans-serif', 'font.sans-serif':['Arial','DejaVu Sans'],
                     'font.size':11, 'axes.labelcolor':muted, 'xtick.color':muted,
                     'ytick.color':muted, 'text.color':ink, 'axes.edgecolor':grid})
fig, axs=plt.subplots(3, 2, figsize=(14,4.95), sharey='row', facecolor=cream)
fig.subplots_adjust(left=.09,right=.985,bottom=.107,top=.88,hspace=.76,wspace=.15)
ends=(48.876,935.125)
times=np.arange(96)/64
lag_samples=np.arange(58)
lag_grid=lag_samples/64
seizure_hz=_features(s[4](ends[1])[None,:])[0,7]
cycle=round(64/seizure_hz)
cycles=np.array([cycle,2*cycle])
for j,(data,end,color,name,source) in enumerate(zip(
    (b,s),ends,(teal,rust),('Deliberate blink','Labeled absence seizure'),
    ('Cap recording · EEG0004','Temple EEG · Fp2–T8'))):
    window=data[4](end)
    x=(window-window.mean()) / np.sqrt(np.mean((window-window.mean())**2))
    # Normalize each window independently so the comparison emphasizes shape
    # and repetition, rather than the original ADC versus EDF amplitude scale.
    power=np.abs(np.fft.rfft(TAPER*x,n=256))**2
    power *= 100/power[4:101].sum()
    cor=np.array([1.]+[np.dot(x[:-lag],x[lag:])/np.linalg.norm(x[:-lag])/np.linalg.norm(x[lag:]) for lag in lag_samples[1:]])
    idx=np.argmin(abs(data[0]['t']-end))
    for ax in axs[:,j]:
        ax.set_facecolor(cream)
        ax.spines[['right','top']].set_visible(False)
        ax.grid(axis='y',color=grid,lw=.65,alpha=.65)
        ax.tick_params(length=3,width=.6,pad=3)
        ax.set_axisbelow(True)
    ax=axs[0,j]
    ax.plot(times,x,color=color,lw=1.9)
    ax.axhline(0,c=grid,lw=.8)
    ax.set(xlim=(0,1.5), ylim=(-2.6,2.6),xticks=[0,.5,1,1.5],yticks=[-2,0,2],xlabel='Time in window (s)')
    ax.xaxis.set_major_formatter(ticker.FormatStrFormatter('%g'))
    x0=ax.get_position().x0
    fig.text(x0,.986,name,va='top',fontsize=18,weight='bold',color=color)
    fig.text(x0,.923,source,va='top',fontsize=11,color=muted)
    ax=axs[1,j]
    ax.plot(FREQS,power,color=color,lw=1.8)
    ax.fill_between(FREQS,0,power,color=color,alpha=.12)
    for mult in (1,2,3):
        at=seizure_hz*mult
        ax.axvline(at,color=rust,lw=.9,ls='--',alpha=.72)
        if j==1:
            ax.text(at+.18,18.9,f'{at:g} Hz',fontsize=9,color=rust,va='top')
    ax.set(xlim=(1,15),ylim=(0,20),xticks=[1,5,10,15],yticks=[0,10,20],xlabel='Frequency (Hz)')
    ax=axs[2,j]
    ax.plot(lag_grid,cor,color=color,lw=1.8)
    ax.axhline(0,c=grid,lw=.85)
    for lag in cycles:
        ax.axvline(lag/64,color=rust,lw=.9,ls='--',alpha=.72)
        ax.scatter(lag/64,cor[lag],c=color,s=26,zorder=4,edgecolors=cream,linewidths=.45)
    ax.set(xlim=(0,.89),ylim=(-1.05,1.06),xticks=[0,.36,.72],yticks=[-1,0,1],xlabel='Time shift (s)')
    print(name, 'amplitude', np.round([x.min(),x.max()],3), 'FFT max',power.max(),
          'one/two cycles',np.round(cor[cycles],3),'score',round(data[1][idx],3))
for ax,label in zip(axs[:,0],('EEG (RMS units)','FFT power (% per bin)','Autocorrelation')):
    ax.set_ylabel(label, labelpad=9)
fig.align_ylabels(axs[:,0])
output = Path(__file__).resolve().parents[2] / 'build/figures'
output.mkdir(parents=True, exist_ok=True)
fig.savefig(output / 'blink-vs-absence.png',dpi=180,facecolor=cream)
