# htdemucs_6s → STFT 없는 계산 구조(onnx). 가중치는 공식 .th(압축 안 한 zip) 안의 자리를 그대로 가리킴
import torch,numpy as np,onnx,zipfile,struct,hashlib,pickle
from onnx import helper,TensorProto as T
_l=torch.load; torch.load=lambda *a,**k:_l(*a,**{**k,"weights_only":False})
from demucs.states import load_model
TH="pkg6/htdemucs_6s.th"
torch.backends.mha.set_fastpath_enabled(False)
m=load_model(TH).cpu().eval(); print(m.sources,m.segment,m.samplerate,getattr(m,"nfft",0)); S=len(m.sources)
m.use_train_segment=False
N=int(7.8*44100); KEEP=100
class Core(torch.nn.Module):
    def __init__(s): super().__init__(); s.m=m
    def forward(s,mix,mag):
        box={}
        m._spec=lambda x: mag; m._magnitude=lambda z: z; m._mask=lambda z,x: x
        def isp(x,length): box["x"]=x; return torch.zeros(1)
        m._ispec=isp
        t=s.m(mix); return box["x"][...,-KEEP:].reshape(1,4*S,2048,KEEP),t[...,-KEEP*1024:].reshape(1,2*S,KEEP*1024)
x=torch.randn(1,2,N); mag=torch.randn(1,4,2048,336)
torch.onnx.export(Core().eval(),(x,mag),"mdl6/skel0.onnx",input_names=["mix","mag"],output_names=["spec","wave"],opset_version=17,dynamo=False,do_constant_folding=False)
g=onnx.load("mdl6/skel0.onnx")
raw=open(TH,"rb").read(); z=zipfile.ZipFile(TH); pos={}
for i in z.infolist():
    if "/data/" in i.filename:
        assert i.compress_type==0; a,b=struct.unpack("<HH",raw[i.header_offset+26:i.header_offset+30]); o=i.header_offset+30+a+b
        pos[(i.file_size,hashlib.sha1(raw[o:o+i.file_size]).hexdigest())]=o
pk=_l(TH,weights_only=False,map_location="cpu")["state"]
new=[];keep=[];used=0;dt={}
for t in g.graph.initializer:
    k=t.name.removeprefix("m."); v=pk.get(k)
    b=v.contiguous().numpy().tobytes() if torch.is_tensor(v) and v.dtype in(torch.float16,torch.float32) and v.ndim else b""
    o=pos.get((len(b),hashlib.sha1(b).hexdigest())) if b else None
    if o is not None and list(t.dims)==list(v.shape):
        half=v.dtype==torch.float16; dt[str(v.dtype)]=dt.get(str(v.dtype),0)+1
        q=onnx.TensorProto(); q.name=t.name+("_h" if half else ""); q.data_type=T.FLOAT16 if half else T.FLOAT; q.dims.extend(t.dims); q.data_location=T.EXTERNAL
        for kk,vv in (("location","htdemucs_6s.th"),("offset",str(o)),("length",str(len(b)))): e=q.external_data.add(); e.key=kk; e.value=vv
        keep.append(q); used+=1
        if half: new.append(helper.make_node("Cast",[q.name],[t.name],to=T.FLOAT))
    else:
        keep.append(t)
        if np.prod(t.dims)>1000: print("안에 남김",t.name,list(t.dims),type(v))
del g.graph.initializer[:]; g.graph.initializer.extend(keep); nodes=new+list(g.graph.node); del g.graph.node[:]; g.graph.node.extend(nodes)
g.doc_string="HTDemucs 6-source network without STFT/iSTFT (weights: Demucs htdemucs_6s, MIT)"
for n in g.graph.node: n.doc_string=""
d=g.SerializeToString(); open("pkg6/htdemucs_6s_core.onnx","wb").write(d); print("쓴 가중치",used,"/",len(pk),dt,"크기",len(d))
