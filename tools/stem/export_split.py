# htdemucs 4갈래 → 계산 구조(onnx) 내보내기 (가중치는 앱이 처음 켤 때 따로 받음). PyTorch · demucs 환경에서 한 번만 돌림
import torch,numpy as np,onnx,json,struct,collections
from onnx import helper,TensorProto as T
from demucs.pretrained import get_model
torch.backends.mha.set_fastpath_enabled(False)
m=get_model("htdemucs").models[0].cpu().eval(); N=int(7.8*44100); KEEP=100        # 뒤쪽 프레임만 내보냄 (2.3초)
class Core(torch.nn.Module):
    def __init__(s): super().__init__(); s.m=m
    def forward(s,mix,mag):
        box={}
        m._spec=lambda x: mag; m._magnitude=lambda z: z; m._mask=lambda z,x: x
        def isp(x,length): box["x"]=x; return torch.zeros(1)
        m._ispec=isp
        t=s.m(mix); return box["x"][...,-KEEP:].reshape(1,16,2048,KEEP),t[...,-KEEP*1024:].reshape(1,8,KEEP*1024)
x=torch.randn(1,2,N); mag=torch.randn(1,4,2048,336)
torch.onnx.export(Core().eval(),(x,mag),"mdl/skel0.onnx",input_names=["mix","mag"],output_names=["spec","wave"],opset_version=17,dynamo=False,do_constant_folding=False)
g=onnx.load("mdl/skel0.onnx")
raw=open("pkg/htdemucs.safetensors","rb").read(8); hl=struct.unpack("<Q",raw)[0]; hd=json.loads(open("pkg/htdemucs.safetensors","rb").read(8+hl)[8:]); hd.pop("__metadata__",None); print(len(hd),collections.Counter(v["dtype"] for v in hd.values()),list(hd)[:3])
new=[];keep=[];used=0
for t in g.graph.initializer:
    k=t.name.removeprefix("m.")
    if k in hd and hd[k]["dtype"] in("F16","F32"):
        v=hd[k]; assert list(t.dims)==v["shape"],(k,list(t.dims),v["shape"]); a,b=v["data_offsets"]; half=v["dtype"]=="F16"
        q=onnx.TensorProto(); q.name=t.name+("_h" if half else ""); q.data_type=T.FLOAT16 if half else T.FLOAT; q.dims.extend(t.dims); q.data_location=T.EXTERNAL
        for kk,vv in (("location","htdemucs.safetensors"),("offset",str(8+hl+a)),("length",str(b-a))): e=q.external_data.add(); e.key=kk; e.value=vv
        keep.append(q); used+=1
        if half: new.append(helper.make_node("Cast",[q.name],[t.name],to=T.FLOAT))
    else: keep.append(t); print("안에 남김",t.name,list(t.dims)) if np.prod(t.dims)>1000 else None
del g.graph.initializer[:]; g.graph.initializer.extend(keep); nodes=new+list(g.graph.node); del g.graph.node[:]; g.graph.node.extend(nodes); g.doc_string="HTDemucs network without STFT/iSTFT (weights: adefossez/HTDemucs, MIT)"
for n in g.graph.node: n.doc_string=""
open("pkg/htdemucs_core.onnx","wb").write(g.SerializeToString()); print("쓴 가중치",used,"/",len(hd))
