import torch,numpy as np,onnx,collections
from demucs.pretrained import get_model
torch.backends.mha.set_fastpath_enabled(False)
m=get_model("htdemucs").models[0].cpu().eval(); N=int(7.8*44100)
spec,ispec=m._spec,m._ispec
class Core(torch.nn.Module):
    def __init__(s): super().__init__(); s.m=m
    def forward(s,mix,mag):
        box={}
        m._spec=lambda x: mag; m._magnitude=lambda z: z; m._mask=lambda z,x: x
        def isp(x,length): box["x"]=x; return torch.zeros(1)
        m._ispec=isp
        t=s.m(mix); return box["x"],t
x=torch.from_numpy(np.fromfile("seg.f32",np.float32).reshape(1,2,-1)); r=np.fromfile("segout.f32",np.float32).reshape(4,2,-1)
z=spec(x); mag=torch.view_as_real(z).permute(0,1,4,2,3).reshape(1,4,z.shape[2],z.shape[3]); print(mag.shape)
c=Core().eval()
with torch.no_grad():
    f,t=c(x,mag); o=torch.view_as_complex(f.view(1,4,2,2,*f.shape[-2:]).permute(0,1,2,4,5,3).contiguous()); y=(ispec(o,N)+t)[0].numpy()
    print("나눈 것 차이 dB",10*np.log10(((y-r)**2).sum()/(r**2).sum()))
    torch.onnx.export(c,(x,mag),"mdl/core.onnx",input_names=["mix","mag"],output_names=["spec","wave"],opset_version=17,dynamo=False,do_constant_folding=True)
