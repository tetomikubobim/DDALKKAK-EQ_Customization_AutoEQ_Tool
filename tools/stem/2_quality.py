import torch,numpy as np,time,json
from demucs.pretrained import get_model
from demucs.apply import apply_model
SR=44100; X=torch.load("x.pt"); A,B=50*SR,170*SR; x=X[:,A-10*SR:B+10*SR]     # 앞뒤 여유 10초
bag=get_model("htdemucs"); m=bag.models[0].cuda().eval(); ft=get_model("htdemucs_ft")
def off(md,sh,ov,seed=0):
    import random; random.seed(seed); torch.manual_seed(seed)
    s=x.std()
    return apply_model(md,(x/s)[None],device="cuda",shifts=sh,overlap=ov)[0].cpu()*s
ref=off(bag,4,.5); one=off(bag,1,.25,7); ftr=off(ft,2,.25)
N=int(7.8*SR); keep=int(4.0*SR)
def sdr(r,e): return float(10*torch.log10((r**2).sum()/((r-e)**2).sum()))
core=slice(10*SR,-10*SR); names=bag.sources
def segs(r,e):   # 1초 조각 중앙값 (조용한 조각 빼고)
    out=[]
    for i in range(4):
        a,b=r[i][:,core],e[i][:,core]; n=a.shape[1]//SR
        a,b=a[:,:n*SR].reshape(2,n,SR),b[:,:n*SR].reshape(2,n,SR); p=(a**2).sum((0,2)); ok=p>p.max()*1e-3
        out.append(round(float((10*torch.log10(p/((a-b)**2).sum((0,2)))) [ok].median()),1))
    return dict(zip(names,out))
gains=torch.tensor([10**(g/20) for g in (-4,3,0,4)])          # 드럼 -4 · 베이스 +3 · 보컬 +4
def mix(s): return x+((gains-1)[:,None,None]*s).sum(0)
def report(tag,e): print(f"{tag:26s}",segs(ref,e),"합친소리 오차 dB %.1f"%(-sdr(mix(ref)[:,core],mix(e)[:,core])),flush=True)
report("파일 처리(한 번)",one); report("파일 처리(고급 모델)",ftr)
for hop_s in (.1,.25,.5):
    hop=int(hop_s*SR); T=x.shape[1]; ends=list(range(10*SR,T,hop)); tails=[]
    with torch.no_grad(),torch.autocast("cuda",dtype=torch.float16):
        for i in range(0,len(ends),8):
            w=torch.stack([x[:,max(0,e-N):e] if e>=N else torch.nn.functional.pad(x[:,:e],(N-e,0)) for e in ends[i:i+8]]).cuda()
            s=w.std((1,2),keepdim=True)+1e-8; y=m(w/s)*s[:,None]
            tails.append(y[...,-keep:].float().cpu())
    tails=torch.cat(tails)
    xf=int(.02*SR); win=torch.hann_window(2*xf)[:xf]
    for la in (0,.02,.05,.1,.25,.5,1,2):
        L=int(la*SR); out=torch.zeros(4,2,T)
        for k,e in enumerate(ends):       # 이번에 내보낼 [e-L-hop-xf, e-L): 앞 xf 는 이전 것과 겹쳐 잇기
            t0=keep-L-hop-xf; c=tails[k][...,t0:keep-L].clone(); s0=e-L-hop-xf
            if k: c[...,:xf]=c[...,:xf]*win+out[...,s0:s0+xf]*(1-win)
            out[...,s0:e-L]=c
        report(f"hop {hop_s} 미래 {la}",out)
        torch.save(out[...,core].half(),f"o_{hop_s}_{la}.pt") if (hop_s,la) in ((.1,0),(.1,.1),(.25,.25),(.25,1)) else None
    del tails
torch.save((x[:,core],ref[...,core].half()),"ref.pt")
