"""General smooth clean-up (tm_wien for any parts): where a lead track is loud in a time/pitch cell (also just before/after:
attacks), the donor track there is mostly that lead. What is removed goes to the leads in proportion.
usage: wien.py run out G donor lead [lead ...]    env TW (frames, default 7)"""
import sys, os, numpy as np, soundfile as sf, hq
from scipy.signal import stft, istft
from scipy.ndimage import maximum_filter, uniform_filter
run,out,G,donor,*leads=sys.argv[1:]; G=float(G); os.makedirs(out,exist_ok=True)
N,H=4096,1024
def ld(c): return sf.read(f'{run}/{c}.mp3')
p,sr=ld(donor); n=len(p)
def ST(x): return [stft(x[:,c],sr,nperseg=N,noverlap=N-H)[2].astype(np.complex64) for c in range(2)]
def IST(Z,k): return np.stack([istft(Z[c],sr,nperseg=N,noverlap=N-H)[1][:k] for c in range(2)],1)
P=ST(p); pm=(np.abs(P[0])+np.abs(P[1]))/2
TW=int(os.environ.get("TW","7")); sm={}; tot=0
for l in leads:
    s,_=ld(l); n=min(n,len(s)); S=ST(s); a=(np.abs(S[0])+np.abs(S[1]))/2; del S,s
    k=min(a.shape[1],pm.shape[1]); a=maximum_filter(a[:,:k],size=(3,TW)); pm=pm[:,:k]; P=[z[:,:k] for z in P]
    sm[l]=a**2; tot=tot+sm[l] if not isinstance(tot,int) else sm[l].copy()
tot=tot[:,:pm.shape[1]]
m=pm**2/(pm**2+G*tot+1e-12); m=uniform_filter(m,size=(1,5))
FMIN=float(os.environ.get("FMIN","0"))
if FMIN>0:
    ff=np.arange(m.shape[0])*sr/N; r=np.clip((ff-FMIN*0.8)/(FMIN*0.4),0,1)[:,None]; m=1-(1-m)*r   # act only above about FMIN
yp=IST([P[c]*m for c in range(2)],n); hq.save(f'{out}/{donor}.mp3',yp,sr)
for l in leads:
    s,_=ld(l); S=ST(s); w=(sm[l][:,:pm.shape[1]]/(tot+1e-12))*(1-m)
    ys=IST([S[c][:,:pm.shape[1]]+P[c]*w for c in range(2)],n); hq.save(f'{out}/{l}.mp3',ys,sr); del S
p=p[:n]; W=10*sr
print(out, donor,'kept per 10 s:',' '.join('%d:%.2f'%(i*10,np.sqrt((yp[i*W:(i+1)*W]**2).sum()/((p[i*W:(i+1)*W]**2).sum()+1e-9))) for i in range(n//W)))
