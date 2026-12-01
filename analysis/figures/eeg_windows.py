from pathlib import Path
import os
import sys
import numpy as np
from scipy import signal

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'analysis/detector/montage_study'))
from features import _features, WINDOW, STEP, FREQS, TAPER, CANDIDATES, LAGS
from study import common_reference_channels, load_adc, EDFSource
from verify import freeze, replay_input
model, threshold=freeze(root/'data/aggregates/frozen_model.json','hard-shape')

def prepare(x,fs,label,pair):
 r,score,active,alerts=replay_input(x,fs,model,threshold,label,pair)
 filt=signal.sosfilt(signal.butter(3,[.85,27],fs=fs,btype='bandpass',output='sos'),x)
 def win(t):
  end=round(t*fs)
  offsets=np.rint(np.arange(1,97)*fs/64).astype(int)
  # features.extract takes end minus reversed offsets; use exactly that indexing.
  return filt[end-offsets[::-1]]
 return r,score,active,alerts,win

x,_=load_adc(root/'data/cap/EEG0004.CSV')
b=prepare(x-2048,250,'blink','cap')
f=next(Path(os.environ.get('TUSZ_DIR', root/'data/clinical/tusz_v2.0.6')).rglob('aaaaafcf_s009_t009.edf'))
src=EDFSource(f,common_reference_channels(f,('FP2','T4')))
x,y=src.read(0,src.n_samples)
s=prepare(x-y,src.fs,'Temple','FP2-T4')
def summarize(z,t):
 idx=np.argmin(abs(z[0]["t"]-t)); t=z[0]["t"][idx]
 f=_features(z[4](t)[None,:])[0]
 np.testing.assert_allclose(f,z[0]['raw'][idx],atol=1e-9)
 print(t,'f,periodicity,harmonic',np.round(f[[7,6,5]],3),'score',round(z[1][idx],3),'active',z[2][idx])
if __name__=='__main__':
 print('seizure alerts near excerpt',[(a,b) for a,b in s[3] if 927<a<940])
 summarize(s,935.125)
 filt=signal.sosfilt(signal.butter(3,[.85,27],fs=250,btype='bandpass',output='sos'),load_adc(root/'data/cap/EEG0004.CSV')[0]-2048)
 for i in sorted(signal.find_peaks(abs(filt),distance=500)[0],key=lambda i:abs(filt[i]),reverse=True)[:24]:
  t=i/250
  if t<1 or t>98.9: continue
  print('peak',round(t,2),round(filt[i],1),end=' ')
  summarize(b,round((t+.75)*8)/8)
