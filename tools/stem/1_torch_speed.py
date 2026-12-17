import torch,time,numpy as np,soundfile as sf,subprocess,sys
from demucs.pretrained import get_model
from demucs.apply import apply_model
src=sys.argv[1]   # 시험할 음악 파일
print(sf.info(src))
raw=subprocess.run(["ffmpeg","-v","error","-i",src,"-ac","2","-ar","44100","-f","f32le","-"],capture_output=True).stdout
x=torch.from_numpy(np.frombuffer(raw,np.float32).copy().reshape(-1,2).T); print("초",x.shape[1]/44100)
torch.save(x,"x.pt")
for name in ("htdemucs","htdemucs_ft"):
    bag=get_model(name); print(name,bag.sources,len(bag.models),float(bag.models[0].segment),bag.samplerate)
    ms=[m.cuda().eval() for m in bag.models]
    print(" params M",sum(p.numel() for p in ms[0].parameters())/1e6)
    for half in (False,True):
        seg=torch.randn(1,2,int(7.8*44100)).cuda()*.1
        with torch.no_grad(), torch.autocast("cuda",dtype=torch.float16,enabled=half):
            t=[]
            for i in range(25):
                torch.cuda.synchronize(); a=time.perf_counter()
                for m in ms: y=m(seg)
                y.cpu(); t.append(time.perf_counter()-a)
        print(" half",half,"ms 중앙 %.1f 최대 %.1f"%(1e3*np.median(t[5:]),1e3*max(t[5:])),"VRAM MB",torch.cuda.max_memory_allocated()/1e6)
bag=get_model("htdemucs"); torch.set_num_threads(8)
m=bag.models[0].cpu().eval(); seg=seg.cpu()
with torch.no_grad():
    for i in range(3): a=time.perf_counter(); m(seg); b=time.perf_counter()-a
print("CPU 8스레드 초",b)
