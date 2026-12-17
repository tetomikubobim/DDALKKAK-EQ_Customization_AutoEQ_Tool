import sys,time,numpy as np,onnxruntime as o
src=open("s6.py",encoding="utf-8").read().split("x=np.fromfile")[0].split("N=343980")[1]; exec("N=343980"+src)
f=sys.argv[1]; cfg=dict(a.split("=") for a in sys.argv[2:]); dev=cfg.pop("device_id","0"); opt=cfg.pop("opt","ENABLE_ALL")
so=o.SessionOptions(); so.enable_mem_pattern=False; so.graph_optimization_level=getattr(o.GraphOptimizationLevel,"ORT_"+opt)
for k in [k for k in cfg if k.startswith("ep.")]: so.add_session_config_entry(k,cfg.pop(k))
s=o.InferenceSession(f,so,providers=[("DmlExecutionProvider",{"device_id":dev,**cfg}),"CPUExecutionProvider"]); print(s.get_provider_options().get("DmlExecutionProvider"),flush=True)
x=np.fromfile("seg.f32",np.float32).reshape(2,-1); r=np.fromfile("segout.f32",np.float32).reshape(4,2,-1); g=stft(x); ts=[];ds=[]
for k in range(30):
    a=time.perf_counter(); q,t=s.run(None,{"mix":x[None],"mag":g}); ts.append(1e3*(time.perf_counter()-a)); 
    if k%6==0: y=istft(q)+t[0]; ds.append(round(float(10*np.log10(((y-r)**2).sum()/(r**2).sum()))))
print(sys.argv[1:],"ms 중앙 %.0f 최대 %.0f"%(np.median(ts[3:]),max(ts[3:])),"차이 dB",ds,flush=True)
