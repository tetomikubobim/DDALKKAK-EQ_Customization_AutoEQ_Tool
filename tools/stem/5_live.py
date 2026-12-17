# 실제 재생처럼: 0.25초마다 새 소리를 받고, 정해진 때까지 끝나는지. 끝부분만 되돌려서 씀
import sys,time,threading,subprocess,numpy as np,onnxruntime as o
src=open("s6.py",encoding="utf-8").read().split("x=np.fromfile")[0].split("N=343980")[1]; exec("N=343980"+src)
f,hop,la,secs=sys.argv[1],float(sys.argv[2]),float(sys.argv[3]),int(sys.argv[4]); SR=44100; hop=int(hop*SR); la=int(la*SR); xf=882
so=o.SessionOptions(); so.enable_mem_pattern=False; so.add_session_config_entry("ep.dml.disable_graph_fusion","1"); so.intra_op_num_threads=1
s=o.InferenceSession(f,so,providers=[("DmlExecutionProvider",{"device_id":0}),"CPUExecutionProvider"])
X=np.fromfile("long.f32",np.float32).reshape(2,-1)     # 42~172초, 재는 곳 50~170
need=la+hop+xf; nf=min(336,-(-(need+3*NF)//H)); win=np.hanning(2*xf+1)[:xf].astype(np.float32)
def tail(q):      # 끝쪽 프레임만 되돌림
    z=q.reshape(8,2,NF//2,-1)[...,-nf:]; z=np.pad(z[:,0]+1j*z[:,1],((0,0),(0,1),(0,2))).transpose(0,2,1); fr=np.fft.irfft(z*np.sqrt(NF),axis=-1).astype(np.float32)*W
    L=NF+(nf+1)*H; y=np.zeros((8,L),np.float32); w=np.zeros(L,np.float32)
    for k in range(nf+2): y[:,k*H:k*H+NF]+=fr[:,k]; w[k*H:k*H+NF]+=W*W
    le=336; first=le-nf+2; end=H//2*3+NF//2+N-first*H; return (y[:,end-need:end]/w[end-need:end]).reshape(4,2,need)
stat=[]; go=True
def mon():
    while go: stat.append([float(v) for v in subprocess.run(["nvidia-smi","--query-gpu=utilization.gpu,power.draw,memory.used","--format=csv,noheader,nounits"],capture_output=True,text=True).stdout.split(",")]); time.sleep(.5)
threading.Thread(target=mon,daemon=True).start()
out=np.zeros((4,2,X.shape[1]),np.float32); e=N+0; t0=time.perf_counter()+.5; ts=[]; k=0; c0=None
while e<=X.shape[1] and k*hop/SR<secs:
    while time.perf_counter()<t0+k*hop/SR: time.sleep(.001)
    if k==5: c0=time.process_time(); w0=time.perf_counter()
    a=time.perf_counter(); w=X[:,e-N:e]; g=w.std()+1e-8; w=w/g
    q,t=s.run(None,{"mix":w[None],"mag":stft(w)}); y=(tail(q)+t[0][...,-need:])*g; y=y[...,:need-la] if la else y
    b=e-need
    if k: y[...,:xf]=y[...,:xf]*win+out[...,b:b+xf]*(1-win)
    out[...,b:e-la]=y; ts.append((time.perf_counter()-a)*1e3); e+=hop; k+=1
cpu=(time.process_time()-c0)/(time.perf_counter()-w0); go=False; ts=np.array(ts[3:])
print(f,f"간격 {hop/SR:.2f} 미래 {la/SR:.2f} | 전체 ms 중앙 {np.median(ts):.0f} 99% {np.percentile(ts,99):.0f} 최대 {ts.max():.0f} / 늦음 {(ts>hop/SR*1e3).sum()} of {len(ts)} | CPU 코어 {cpu:.2f} | GPU %·W·MB {np.mean(stat[4:],0).round(0)}")
r=np.fromfile("longref.f32",np.float32).reshape(4,2,-1); u=out[...,8*SR:8*SR+r.shape[-1]]; m=min(int((secs-2)*SR),r.shape[-1]-SR)
sl=slice(SR*1,m); oo=np.fromfile("longo.f32",np.float32).reshape(r.shape)
S=lambda a,b:round(float(10*np.log10((a**2).sum()/((a-b)**2).sum())),1)
print("  드럼·베이스·나머지·보컬 dB",[S(r[i][:,sl],u[i][:,sl]) for i in range(4)],"| PyTorch(0.25/0.25) 같은 구간",[S(r[i][:,sl],oo[i][:,sl]) for i in range(4)],flush=True)
