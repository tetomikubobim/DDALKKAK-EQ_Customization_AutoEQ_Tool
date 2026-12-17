import sys,time,numpy as np,onnxruntime as o
f,dev,opt=sys.argv[1:4]; so=o.SessionOptions(); so.graph_optimization_level=getattr(o.GraphOptimizationLevel,"ORT_"+opt); P=["CPUExecutionProvider"]
if dev!="cpu": so.enable_mem_pattern=False; P=[("DmlExecutionProvider",{"device_id":int(dev)})]+P
N=343980; H=1024; NF=4096; W=np.hanning(NF+1)[:-1].astype(np.float32)
def stft(x):       # demucs _spec 과 같음
    le=-(-N//H); p=H//2*3; x=np.pad(x,((0,0),(p,p+le*H-N)),mode="reflect"); x=np.pad(x,((0,0),(NF//2,NF//2)),mode="reflect")
    fr=np.lib.stride_tricks.sliding_window_view(x,NF,-1)[:,::H]; z=np.fft.rfft(fr*W,axis=-1)/np.sqrt(NF); z=z.transpose(0,2,1)[:,:-1,2:2+le]
    return np.stack([z.real,z.imag],1).reshape(1,4,NF//2,le).astype(np.float32)
def istft(s):
    le=s.shape[-1]; s=s.reshape(8,2,NF//2,le); z=s[:,0]+1j*s[:,1]; z=np.pad(z,((0,0),(0,1),(2,2))).transpose(0,2,1)
    fr=np.fft.irfft(z*np.sqrt(NF),axis=-1).astype(np.float32)*W; L=NF+(le+3)*H; y=np.zeros((8,L),np.float32); w=np.zeros(L,np.float32)
    for k in range(le+4): y[:,k*H:k*H+NF]+=fr[:,k]; w[k*H:k*H+NF]+=W*W
    p=H//2*3+NF//2; return (y[:,p:p+N]/w[p:p+N]).reshape(4,2,N)
x=np.fromfile("seg.f32",np.float32).reshape(2,-1); r=np.fromfile("segout.f32",np.float32).reshape(4,2,-1)
a=time.time(); s=o.InferenceSession(f,so,providers=P); print("load %.1f"%(time.time()-a),flush=True)
ts=[];tc=[]
for k in range(5 if dev=="cpu" else 40):
    a=time.perf_counter(); g=stft(x); b=time.perf_counter(); q,t=s.run(None,{"mix":x[None],"mag":g}); c=time.perf_counter(); y=istft(q)+t[0]; e=time.perf_counter(); ts.append((c-b)*1e3); tc.append((e-c+b-a)*1e3)
print(f,dev,opt,"신경망 ms 처음 %.0f 중앙 %.0f 최대 %.0f | STFT(파이썬) %.0f"%(ts[0],np.median(ts[2:]),max(ts[2:]),np.median(tc)),"차이 dB %.0f"%(10*np.log10(((y-r)**2).sum()/(r**2).sum())),flush=True)
