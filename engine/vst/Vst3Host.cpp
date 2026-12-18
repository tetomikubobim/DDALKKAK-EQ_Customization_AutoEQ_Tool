#include "Vst3Host.h"

#include <windows.h>

#include "pluginterfaces/base/ibstream.h"
#include "pluginterfaces/base/ipluginbase.h"
#include "pluginterfaces/gui/iplugview.h"
#include "pluginterfaces/vst/ivstattributes.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivsteditcontroller.h"
#include "pluginterfaces/vst/ivstevents.h"
#include "pluginterfaces/vst/ivsthostapplication.h"
#include "pluginterfaces/vst/ivstmessage.h"
#include "pluginterfaces/vst/ivstparameterchanges.h"
#include "pluginterfaces/vst/ivstprocesscontext.h"
#include "pluginterfaces/vst/vstspeaker.h"

#include <algorithm>
#include "PluginGuard.h"

#include <atomic>
#include <cstring>
#include <functional>
#include <map>
#include <mutex>

using namespace Steinberg;
using namespace Steinberg::Vst;

namespace ddk
{
namespace
{
// ---------- 공용: 참조 세기 ----------
template <class... I>
class Obj : public I...
{
public:
	virtual ~Obj() = default;
	uint32 PLUGIN_API addRef() override { return ++refs_; }
	uint32 PLUGIN_API release() override
	{
		uint32 r = --refs_;
		if (r == 0)
			delete this;
		return r;
	}

protected:
	std::atomic<uint32> refs_{1};
};

#define DDK_QI(Iface)                                         \
	if (FUnknownPrivate::iidEqual(_iid, Iface::iid))           \
	{                                                         \
		addRef();                                             \
		*obj = static_cast<Iface*>(this);                     \
		return kResultOk;                                     \
	}

// ---------- 메모리 스트림 (상태 주고받기) ----------
class MemStream : public Obj<IBStream>
{
public:
	std::vector<uint8_t> data;
	int64 pos = 0;
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IBStream)
		if (FUnknownPrivate::iidEqual(_iid, FUnknown::iid))
		{
			addRef();
			*obj = static_cast<IBStream*>(this);
			return kResultOk;
		}
		*obj = nullptr;
		return kNoInterface;
	}
	tresult PLUGIN_API read(void* buffer, int32 n, int32* got) override
	{
		int64 k = (std::max<int64>)(0, (std::min<int64>)(n, static_cast<int64>(data.size()) - pos));
		if (k > 0)
			memcpy(buffer, data.data() + pos, static_cast<size_t>(k));
		pos += k;
		if (got)
			*got = static_cast<int32>(k);
		return kResultOk;
	}
	tresult PLUGIN_API write(void* buffer, int32 n, int32* wrote) override
	{
		if (n < 0)
			return kInvalidArgument;
		if (pos + n > static_cast<int64>(data.size()))
			data.resize(static_cast<size_t>(pos + n));
		memcpy(data.data() + pos, buffer, static_cast<size_t>(n));
		pos += n;
		if (wrote)
			*wrote = n;
		return kResultOk;
	}
	tresult PLUGIN_API seek(int64 p, int32 mode, int64* result) override
	{
		int64 np = mode == kIBSeekSet ? p : mode == kIBSeekCur ? pos + p : static_cast<int64>(data.size()) + p;
		if (np < 0)
			return kInvalidArgument;
		pos = np;
		if (result)
			*result = pos;
		return kResultOk;
	}
	tresult PLUGIN_API tell(int64* p) override
	{
		if (p)
			*p = pos;
		return kResultOk;
	}
};

// ---------- 메시지 (컴포넌트 ↔ 컨트롤러) ----------
class AttrList : public Obj<IAttributeList>
{
public:
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IAttributeList)
		*obj = nullptr;
		return kNoInterface;
	}
	tresult PLUGIN_API setInt(AttrID id, int64 v) override { return set(id, &v, sizeof(v)); }
	tresult PLUGIN_API getInt(AttrID id, int64& v) override { return get(id, &v, sizeof(v)); }
	tresult PLUGIN_API setFloat(AttrID id, double v) override { return set(id, &v, sizeof(v)); }
	tresult PLUGIN_API getFloat(AttrID id, double& v) override { return get(id, &v, sizeof(v)); }
	tresult PLUGIN_API setString(AttrID id, const TChar* s) override
	{
		size_t n = 0;
		while (s && s[n])
			n++;
		return set(id, s, (n + 1) * sizeof(TChar));
	}
	tresult PLUGIN_API getString(AttrID id, TChar* s, uint32 sizeInBytes) override
	{
		auto it = vals_.find(id);
		if (it == vals_.end() || sizeInBytes == 0)
			return kResultFalse;
		size_t n = (std::min)(static_cast<size_t>(sizeInBytes), it->second.size());
		memcpy(s, it->second.data(), n);
		s[sizeInBytes / sizeof(TChar) - 1] = 0;
		return kResultOk;
	}
	tresult PLUGIN_API setBinary(AttrID id, const void* d, uint32 n) override { return set(id, d, n); }
	tresult PLUGIN_API getBinary(AttrID id, const void*& d, uint32& n) override
	{
		auto it = vals_.find(id);
		if (it == vals_.end())
			return kResultFalse;
		d = it->second.data();
		n = static_cast<uint32>(it->second.size());
		return kResultOk;
	}

private:
	tresult set(AttrID id, const void* d, size_t n)
	{
		if (!id)
			return kInvalidArgument;
		auto& v = vals_[id];
		v.assign(static_cast<const uint8_t*>(d), static_cast<const uint8_t*>(d) + n);
		return kResultOk;
	}
	tresult get(AttrID id, void* d, size_t n)
	{
		auto it = vals_.find(id ? id : "");
		if (it == vals_.end() || it->second.size() != n)
			return kResultFalse;
		memcpy(d, it->second.data(), n);
		return kResultOk;
	}
	std::map<std::string, std::vector<uint8_t>> vals_;
};

class Message : public Obj<IMessage>
{
public:
	Message() { attrs_ = new AttrList(); }
	~Message() override { attrs_->release(); }
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IMessage)
		*obj = nullptr;
		return kNoInterface;
	}
	FIDString PLUGIN_API getMessageID() override { return id_.c_str(); }
	void PLUGIN_API setMessageID(FIDString id) override { id_ = id ? id : ""; }
	IAttributeList* PLUGIN_API getAttributes() override { return attrs_; }

private:
	std::string id_;
	AttrList* attrs_;
};

class HostApp : public Obj<IHostApplication>
{
public:
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IHostApplication)
		if (FUnknownPrivate::iidEqual(_iid, FUnknown::iid))
		{
			addRef();
			*obj = static_cast<IHostApplication*>(this);
			return kResultOk;
		}
		*obj = nullptr;
		return kNoInterface;
	}
	tresult PLUGIN_API getName(String128 name) override
	{
		const char16_t* n = u"DDALKKAK EQ";
		int i = 0;
		for (; n[i] && i < 127; i++)
			name[i] = n[i];
		name[i] = 0;
		return kResultOk;
	}
	tresult PLUGIN_API createInstance(TUID cid, TUID _iid, void** obj) override
	{
		if (FUnknownPrivate::iidEqual(cid, IMessage::iid) && FUnknownPrivate::iidEqual(_iid, IMessage::iid))
		{
			*obj = static_cast<IMessage*>(new Message());
			return kResultOk;
		}
		if (FUnknownPrivate::iidEqual(cid, IAttributeList::iid) && FUnknownPrivate::iidEqual(_iid, IAttributeList::iid))
		{
			*obj = static_cast<IAttributeList*>(new AttrList());
			return kResultOk;
		}
		*obj = nullptr;
		return kResultFalse;
	}
};

// 편집 창에서 바뀐 값 → 다음 처리 블록으로 (편집 도구에서만 생김)
struct EditInbox
{
	std::mutex m;
	std::vector<std::pair<ParamID, ParamValue>> items;
	std::atomic<bool> any{false};
};

class Handler : public Obj<IComponentHandler>
{
public:
	EditInbox* inbox = nullptr;
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IComponentHandler)
		*obj = nullptr;
		return kNoInterface;
	}
	tresult PLUGIN_API beginEdit(ParamID) override { return kResultOk; }
	tresult PLUGIN_API performEdit(ParamID id, ParamValue v) override
	{
		if (inbox)
		{
			std::lock_guard<std::mutex> lk(inbox->m);
			inbox->items.push_back({id, v});
			inbox->any = true;
		}
		return kResultOk;
	}
	tresult PLUGIN_API endEdit(ParamID) override { return kResultOk; }
	tresult PLUGIN_API restartComponent(int32) override { return kResultOk; }
};

class Frame : public Obj<IPlugFrame>
{
public:
	std::function<void(int, int)>* resize = nullptr;
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IPlugFrame)
		*obj = nullptr;
		return kNoInterface;
	}
	tresult PLUGIN_API resizeView(IPlugView* view, ViewRect* r) override
	{
		if (!view || !r)
			return kInvalidArgument;
		if (resize && *resize)
			(*resize)(r->getWidth(), r->getHeight());
		view->onSize(r);
		return kResultOk;
	}
};

// ---------- 파라미터 바뀜 (설정 값 → 첫 블록) ----------
class Queue : public Obj<IParamValueQueue>
{
public:
	ParamID id = 0;
	ParamValue value = 0;
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IParamValueQueue)
		*obj = nullptr;
		return kNoInterface;
	}
	ParamID PLUGIN_API getParameterId() override { return id; }
	int32 PLUGIN_API getPointCount() override { return 1; }
	tresult PLUGIN_API getPoint(int32 index, int32& offset, ParamValue& v) override
	{
		if (index != 0)
			return kResultFalse;
		offset = 0;
		v = value;
		return kResultOk;
	}
	tresult PLUGIN_API addPoint(int32, ParamValue, int32& index) override
	{
		index = 0;
		return kResultFalse;
	}
};

class Changes : public Obj<IParameterChanges>
{
public:
	std::vector<Queue*> queues;   // 미리 만들어 둠 (오디오 스레드에서 할당 없음)
	int32 active = 0;
	~Changes() override
	{
		for (auto* q : queues)
			q->release();
	}
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IParameterChanges)
		*obj = nullptr;
		return kNoInterface;
	}
	int32 PLUGIN_API getParameterCount() override { return active; }
	IParamValueQueue* PLUGIN_API getParameterData(int32 i) override
	{
		return i >= 0 && i < active ? queues[static_cast<size_t>(i)] : nullptr;
	}
	IParamValueQueue* PLUGIN_API addParameterData(const ParamID&, int32& index) override
	{
		index = 0;
		return nullptr;   // 플러그인이 내보내는 바뀜은 버림
	}
};

class NoEvents : public Obj<IEventList>
{
public:
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		DDK_QI(IEventList)
		*obj = nullptr;
		return kNoInterface;
	}
	int32 PLUGIN_API getEventCount() override { return 0; }
	tresult PLUGIN_API getEvent(int32, Event&) override { return kResultFalse; }
	tresult PLUGIN_API addEvent(Event&) override { return kResultOk; }
};

// ---------- 모듈 (DLL) ----------
struct Module
{
	HMODULE dll = nullptr;
	IPluginFactory* factory = nullptr;
	int users = 0;
	bool tainted = false;   // 이 DLL 의 플러그인이 터진 적 있음 → 내리지 않음
};
std::mutex g_modMutex;
std::map<std::wstring, Module> g_modules;

typedef IPluginFactory*(PLUGIN_API* GetFactoryProc)();
typedef bool(PLUGIN_API* InitProc)();
typedef bool(PLUGIN_API* ExitProc)();

std::wstring ModulePath(const std::wstring& path)
{
	DWORD a = GetFileAttributesW(path.c_str());
	if (a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY))
	{
		// 묶음: X.vst3\Contents\x86_64-win\X.vst3
		std::wstring name = path;
		while (!name.empty() && (name.back() == L'\\' || name.back() == L'/'))
			name.pop_back();
		size_t s = name.find_last_of(L"\\/");
		std::wstring leaf = s == std::wstring::npos ? name : name.substr(s + 1);
		std::wstring inside = name + L"\\Contents\\x86_64-win\\" + leaf;
		if (GetFileAttributesW(inside.c_str()) != INVALID_FILE_ATTRIBUTES)
			return inside;
		WIN32_FIND_DATAW fd;
		HANDLE h = FindFirstFileW((name + L"\\Contents\\x86_64-win\\*.vst3").c_str(), &fd);
		if (h != INVALID_HANDLE_VALUE)
		{
			FindClose(h);
			return name + L"\\Contents\\x86_64-win\\" + fd.cFileName;
		}
	}
	return path;
}

std::wstring Wide(const char* s)
{
	int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, nullptr, 0);
	std::wstring w(n > 0 ? n - 1 : 0, L'\0');
	if (n > 1)
		MultiByteToWideChar(CP_UTF8, 0, s, -1, w.data(), n);
	return w;
}

std::wstring Wide16(const TChar* s)
{
	std::wstring w;
	for (int i = 0; s[i] && i < 128; i++)
		w += static_cast<wchar_t>(s[i]);
	return w;
}

SpeakerArrangement ArrangementFor(int ch)
{
	switch (ch)
	{
	case 1: return SpeakerArr::kMono;
	case 2: return SpeakerArr::kStereo;
	case 3: return SpeakerArr::k30Cine;
	case 4: return SpeakerArr::k40Music;
	case 5: return SpeakerArr::k41Music;
	case 6: return SpeakerArr::k51;
	case 7: return SpeakerArr::k61Music;
	case 8: return SpeakerArr::k71Music;    // Windows 7.1 (뒤 + 옆)
	case 10: return SpeakerArr::k71_2;
	case 12: return SpeakerArr::k71_4;
	case 14: return SpeakerArr::k71_6;
	default: break;
	}
	// 이름 없는 채널 수: 앞에서부터 비트를 채움
	SpeakerArrangement a = 0;
	for (int i = 0; i < ch && i < 64; i++)
		a |= (static_cast<SpeakerArrangement>(1) << i);
	return a;
}

int Count(SpeakerArrangement a)
{
	int n = 0;
	for (; a; a &= a - 1)
		n++;
	return n;
}
}  // namespace

// ---------- 본체 ----------
struct Vst3Plugin::Impl
{
	std::wstring modPath;
	std::wstring path;   // 불러온 경로 (기록용)
	IPluginFactory* factory = nullptr;
	IComponent* comp = nullptr;
	IAudioProcessor* proc = nullptr;
	IEditController* ctrl = nullptr;
	bool ctrlIsComp = false;
	IConnectionPoint* cpComp = nullptr;
	IConnectionPoint* cpCtrl = nullptr;
	HostApp* host = nullptr;
	Handler* handler = nullptr;
	Changes* changes = nullptr;
	Changes* outChanges = nullptr;
	NoEvents* events = nullptr;
	bool active = false, processing = false;
	ProcessContext ctx = {};
	std::vector<std::pair<ParamID, ParamValue>> pending;   // 첫 블록에 보낼 값
	bool sendPending = false;
	int maxFrames = 0;
	std::vector<std::vector<float>> scratchIn, scratchOut;
	std::vector<float*> inPtrs, outPtrs;
	EditInbox inbox;
	IPlugView* view = nullptr;
	Frame* frame = nullptr;
};

Vst3Plugin::Vst3Plugin() : d_(new Impl()) {}

void Vst3Plugin::ReleaseObjects()
{
	Impl& d = *d_;
	CloseEditor();
	if (d.processing && d.proc)
		d.proc->setProcessing(false);
	if (d.active && d.comp)
		d.comp->setActive(false);
	if (d.cpComp && d.cpCtrl)
	{
		d.cpComp->disconnect(d.cpCtrl);
		d.cpCtrl->disconnect(d.cpComp);
	}
	if (d.cpComp)
		d.cpComp->release();
	if (d.cpCtrl)
		d.cpCtrl->release();
	if (d.ctrl)
	{
		d.ctrl->setComponentHandler(nullptr);
		if (!d.ctrlIsComp)
			d.ctrl->terminate();
		d.ctrl->release();
	}
	if (d.proc)
		d.proc->release();
	if (d.comp)
	{
		d.comp->terminate();
		d.comp->release();
	}
	for (auto* o : std::initializer_list<FUnknown*>{d.host, d.handler, d.changes, d.outChanges, d.events})
		if (o)
			o->release();
}

Vst3Plugin::~Vst3Plugin()
{
	Impl& d = *d_;
	if (!Crashed())
		Call([&] { ReleaseObjects(); });   // 터진 플러그인은 정리 코드도 안 부름 (남은 것은 그대로 둠)
	if (!d.modPath.empty())
	{
		std::lock_guard<std::mutex> lk(g_modMutex);
		auto it = g_modules.find(d.modPath);
		if (it != g_modules.end() && --it->second.users == 0 && !Crashed() && !it->second.tainted)
		{
			Module m = it->second;
			bool ok = !m.factory || GuardedCall([&] { m.factory->release(); }, Who());
			if (ok)
				if (auto ex = reinterpret_cast<ExitProc>(GetProcAddress(m.dll, "ExitDll")))
					ok = static_cast<bool>(GuardedCall([&] { ex(); }, Who()));
			if (ok)
			{
				FreeLibrary(m.dll);
				g_modules.erase(it);
			}
			else
				it->second.tainted = true;
		}
		else if (it != g_modules.end() && Crashed())
			it->second.tainted = true;   // 터진 적 있는 DLL 은 내리지 않음
	}
}

const wchar_t* Vst3Plugin::Who() const
{
	return !name_.empty() ? name_.c_str() : d_->path.c_str();
}

template <class F>
bool Vst3Plugin::Call(F&& f)
{
	if (Crashed())
		return false;
	if (GuardedCall(std::forward<F>(f), Who()))
		return true;
	MarkCrashed();
	return false;
}

bool Vst3Plugin::Load(const std::wstring& path, std::wstring& err)
{
	bool ok = false;
	d_->path = path;   // 이름을 알기 전 기록용
	if (!Call([&] { ok = LoadImpl(path, err); }))
	{
		err = L"plug-in crashed while loading: " + path;
		return false;
	}
	return ok;
}

bool Vst3Plugin::SetState(const std::vector<uint8_t>& data, std::wstring& err)
{
	bool ok = false;
	if (!Call([&] { ok = SetStateImpl(data, err); }))
	{
		err = L"plug-in crashed while restoring ChunkData";
		return false;
	}
	return ok;
}

bool Vst3Plugin::GetState(std::vector<uint8_t>& data)
{
	bool ok = false;
	return Call([&] { ok = GetStateImpl(data); }) && ok;
}

std::vector<std::wstring> Vst3Plugin::ParamNames()
{
	std::vector<std::wstring> out;
	Call([&] { out = ParamNamesImpl(); });
	return out;
}

bool Vst3Plugin::SetParam(const std::wstring& key, double value, std::wstring& err)
{
	bool ok = false;
	if (!Call([&] { ok = SetParamImpl(key, value, err); }))
	{
		err = L"plug-in crashed while setting " + key;
		return false;
	}
	return ok;
}

bool Vst3Plugin::Prepare(double fs, int maxFrames, int inCh, int outCh, std::wstring& err)
{
	bool ok = false;
	if (!Call([&] { ok = PrepareImpl(fs, maxFrames, inCh, outCh, err); }))
	{
		err = L"plug-in crashed while getting ready";
		return false;
	}
	return ok;
}

bool Vst3Plugin::LoadImpl(const std::wstring& path, std::wstring& err)
{
	Impl& d = *d_;
	std::wstring mp = ModulePath(path);
	{
		std::lock_guard<std::mutex> lk(g_modMutex);
		Module& m = g_modules[mp];
		if (!m.dll)
		{
			m.dll = LoadLibraryExW(mp.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
			if (!m.dll)
			{
				g_modules.erase(mp);
				err = L"cannot load plug-in " + mp + L" (error " + std::to_wstring(GetLastError()) + L")";
				return false;
			}
			bool initOk = true;
			if (auto init = reinterpret_cast<InitProc>(GetProcAddress(m.dll, "InitDll")))
				initOk = static_cast<bool>(GuardedCall([&] { init(); }, mp.c_str()));
			auto gf = reinterpret_cast<GetFactoryProc>(GetProcAddress(m.dll, "GetPluginFactory"));
			IPluginFactory* f = nullptr;
			if (initOk && gf && !GuardedCall([&] { f = gf(); }, mp.c_str()))
				f = nullptr;
			m.factory = f;
			if (!initOk)
			{
				g_modules.erase(mp);   // 터진 DLL 은 내리지 않음
				MarkCrashed();
				err = L"plug-in crashed while starting: " + mp;
				return false;
			}
			if (!m.factory)
			{
				FreeLibrary(m.dll);
				g_modules.erase(mp);
				err = L"not a VST3 plug-in (no GetPluginFactory): " + mp;
				return false;
			}
		}
		m.users++;
		d.modPath = mp;
		d.factory = m.factory;
	}
	// 오디오 효과 클래스 찾기
	int32 n = d.factory->countClasses();
	TUID cid = {};
	bool found = false;
	for (int32 i = 0; i < n && !found; i++)
	{
		PClassInfo ci;
		if (d.factory->getClassInfo(i, &ci) == kResultOk && strcmp(ci.category, kVstAudioEffectClass) == 0)
		{
			memcpy(cid, ci.cid, sizeof(TUID));
			name_ = Wide(ci.name);
			found = true;
		}
	}
	if (!found)
	{
		err = L"no audio effect class in " + mp;
		return false;
	}
	d.host = new HostApp();
	d.handler = new Handler();
	d.handler->inbox = &d.inbox;
	if (d.factory->createInstance(cid, IComponent::iid, reinterpret_cast<void**>(&d.comp)) != kResultOk || !d.comp)
	{
		err = L"cannot create " + name_;
		return false;
	}
	if (d.comp->initialize(d.host) != kResultOk)
	{
		d.comp->release();
		d.comp = nullptr;
		err = L"plug-in refused to initialize: " + name_;
		return false;
	}
	if (d.comp->queryInterface(IAudioProcessor::iid, reinterpret_cast<void**>(&d.proc)) != kResultOk || !d.proc)
	{
		err = L"plug-in has no audio processor: " + name_;
		return false;
	}
	// 컨트롤러: 같은 객체이거나 따로
	if (d.comp->queryInterface(IEditController::iid, reinterpret_cast<void**>(&d.ctrl)) == kResultOk && d.ctrl)
		d.ctrlIsComp = true;
	else
	{
		TUID ccid;
		if (d.comp->getControllerClassId(ccid) == kResultOk &&
			d.factory->createInstance(ccid, IEditController::iid, reinterpret_cast<void**>(&d.ctrl)) == kResultOk && d.ctrl)
		{
			if (d.ctrl->initialize(d.host) != kResultOk)
			{
				d.ctrl->release();
				d.ctrl = nullptr;
			}
		}
	}
	if (d.ctrl)
	{
		d.ctrl->setComponentHandler(d.handler);
		if (!d.ctrlIsComp &&
			d.comp->queryInterface(IConnectionPoint::iid, reinterpret_cast<void**>(&d.cpComp)) == kResultOk &&
			d.ctrl->queryInterface(IConnectionPoint::iid, reinterpret_cast<void**>(&d.cpCtrl)) == kResultOk)
		{
			d.cpComp->connect(d.cpCtrl);
			d.cpCtrl->connect(d.cpComp);
		}
		// 처음 상태를 컨트롤러에 알려 줌
		MemStream* s = new MemStream();
		if (d.comp->getState(s) == kResultOk)
		{
			s->pos = 0;
			d.ctrl->setComponentState(s);
		}
		s->release();
	}
	d.changes = new Changes();
	d.outChanges = new Changes();
	d.events = new NoEvents();
	return true;
}

bool Vst3Plugin::SetStateImpl(const std::vector<uint8_t>& data, std::wstring& err)
{
	Impl& d = *d_;
	if (!d.comp)
		return false;
	MemStream* s = new MemStream();
	s->data = data;
	tresult r = d.comp->setState(s);
	if (r == kResultOk && d.ctrl)
	{
		s->pos = 0;
		d.ctrl->setComponentState(s);
	}
	s->release();
	if (r != kResultOk)
	{
		err = L"plug-in rejected the saved state (ChunkData)";
		return false;
	}
	return true;
}

bool Vst3Plugin::GetStateImpl(std::vector<uint8_t>& data)
{
	Impl& d = *d_;
	if (!d.comp)
		return false;
	MemStream* s = new MemStream();
	bool ok = d.comp->getState(s) == kResultOk;
	if (ok)
		data = s->data;
	s->release();
	return ok;
}

std::vector<std::wstring> Vst3Plugin::ParamNamesImpl()
{
	std::vector<std::wstring> out;
	Impl& d = *d_;
	if (!d.ctrl)
		return out;
	int32 n = d.ctrl->getParameterCount();
	for (int32 i = 0; i < n; i++)
	{
		ParameterInfo pi = {};
		if (d.ctrl->getParameterInfo(i, pi) == kResultOk)
			out.push_back(std::to_wstring(pi.id) + L"\t" + Wide16(pi.title));
	}
	return out;
}

bool Vst3Plugin::SetParamImpl(const std::wstring& key, double value, std::wstring& err)
{
	Impl& d = *d_;
	if (!d.ctrl)
	{
		err = L"plug-in has no parameters";
		return false;
	}
	int32 n = d.ctrl->getParameterCount();
	bool numeric = !key.empty() && std::all_of(key.begin(), key.end(), [](wchar_t c) { return iswdigit(c); });
	for (int32 i = 0; i < n; i++)
	{
		ParameterInfo pi = {};
		if (d.ctrl->getParameterInfo(i, pi) != kResultOk)
			continue;
		bool match = numeric ? std::to_wstring(pi.id) == key : _wcsicmp(Wide16(pi.title).c_str(), key.c_str()) == 0;
		if (!match)
			continue;
		value = (std::min)(1.0, (std::max)(0.0, value));
		d.ctrl->setParamNormalized(pi.id, value);
		d.pending.push_back({pi.id, value});
		return true;
	}
	err = L"unknown parameter " + key;
	return false;
}

bool Vst3Plugin::PrepareImpl(double fs, int maxFrames, int inCh, int outCh, std::wstring& err)
{
	Impl& d = *d_;
	if (!d.proc)
		return false;
	// 버스: 주 오디오 버스만 켬
	int32 nin = d.comp->getBusCount(kAudio, kInput), nout = d.comp->getBusCount(kAudio, kOutput);
	if (nout < 1)
	{
		err = L"plug-in has no audio output";
		return false;
	}
	BusInfo bi = {};
	int defIn = 0, defOut = 0;
	if (nin > 0 && d.comp->getBusInfo(kAudio, kInput, 0, bi) == kResultOk)
		defIn = bi.channelCount;
	if (d.comp->getBusInfo(kAudio, kOutput, 0, bi) == kResultOk)
		defOut = bi.channelCount;
	if (inCh <= 0)
		inCh = defIn > 0 ? defIn : 2;
	if (outCh <= 0)
		outCh = defOut > 0 ? defOut : inCh;
	if (nin < 1)
		inCh = 0;
	std::vector<SpeakerArrangement> ins(static_cast<size_t>((std::max)(nin, 0)), 0), outs(static_cast<size_t>(nout), 0);
	for (int32 i = 0; i < nin; i++)
	{
		SpeakerArrangement a = 0;
		d.proc->getBusArrangement(kInput, i, a);
		ins[static_cast<size_t>(i)] = i == 0 ? ArrangementFor(inCh) : a;
	}
	for (int32 i = 0; i < nout; i++)
	{
		SpeakerArrangement a = 0;
		d.proc->getBusArrangement(kOutput, i, a);
		outs[static_cast<size_t>(i)] = i == 0 ? ArrangementFor(outCh) : a;
	}
	d.proc->setBusArrangements(ins.data(), nin, outs.data(), nout);
	// 받아들였는지 실제 배치로 확인
	SpeakerArrangement gotIn = 0, gotOut = 0;
	if (nin > 0)
		d.proc->getBusArrangement(kInput, 0, gotIn);
	d.proc->getBusArrangement(kOutput, 0, gotOut);
	if ((nin > 0 && Count(gotIn) != inCh) || Count(gotOut) != outCh)
	{
		err = L"plug-in does not accept " + std::to_wstring(inCh) + L" in / " + std::to_wstring(outCh) +
			L" out (it offers " + std::to_wstring(Count(gotIn)) + L" / " + std::to_wstring(Count(gotOut)) + L")";
		return false;
	}
	for (int32 i = 0; i < nin; i++)
		d.comp->activateBus(kAudio, kInput, i, i == 0);
	for (int32 i = 0; i < nout; i++)
		d.comp->activateBus(kAudio, kOutput, i, i == 0);
	int32 nev = d.comp->getBusCount(kEvent, kInput);
	for (int32 i = 0; i < nev; i++)
		d.comp->activateBus(kEvent, kInput, i, false);
	if (d.proc->canProcessSampleSize(kSample32) != kResultOk)
	{
		err = L"plug-in cannot process 32-bit float";
		return false;
	}
	ProcessSetup setup = {kRealtime, kSample32, maxFrames, fs};
	if (d.proc->setupProcessing(setup) != kResultOk)
	{
		err = L"plug-in refused the processing setup";
		return false;
	}
	if (d.comp->setActive(true) != kResultOk)
	{
		err = L"plug-in refused to activate";
		return false;
	}
	d.active = true;
	d.proc->setProcessing(true);   // 일부 플러그인은 kNotImplemented 를 돌려줌 — 괜찮음
	d.processing = true;
	inCh_ = inCh;
	outCh_ = outCh;
	latency_ = static_cast<int>(d.proc->getLatencySamples());
	d.maxFrames = maxFrames;
	// 파라미터 큐 미리 만들기
	for (size_t i = 0; i < d.pending.size(); i++)
	{
		Queue* q = new Queue();
		q->id = d.pending[i].first;
		q->value = d.pending[i].second;
		d.changes->queues.push_back(q);
	}
	d.sendPending = !d.pending.empty();
	d.ctx.sampleRate = fs;
	d.ctx.tempo = 120;
	d.ctx.timeSigNumerator = 4;
	d.ctx.timeSigDenominator = 4;
	d.ctx.state = ProcessContext::kPlaying | ProcessContext::kTempoValid | ProcessContext::kTimeSigValid;
	d.scratchIn.assign(static_cast<size_t>(inCh), std::vector<float>(static_cast<size_t>(maxFrames), 0.0f));
	d.scratchOut.assign(static_cast<size_t>(outCh), std::vector<float>(static_cast<size_t>(maxFrames), 0.0f));
	return true;
}

void Vst3Plugin::Process(const float* const* in, float* const* out, int frames)
{
	Impl& d = *d_;
	auto passThrough = [&] { PassThrough(in, out, frames); };
	if (failed_ || !d.processing || frames > d.maxFrames)
	{
		passThrough();
		return;
	}
	AudioBusBuffers ib = {}, ob = {};
	ib.numChannels = inCh_;
	ib.channelBuffers32 = const_cast<float**>(in);
	ob.numChannels = outCh_;
	ob.channelBuffers32 = const_cast<float**>(out);
	ProcessData pd;
	pd.processMode = kRealtime;
	pd.symbolicSampleSize = kSample32;
	pd.numSamples = frames;
	pd.numInputs = inCh_ > 0 ? 1 : 0;
	pd.numOutputs = 1;
	pd.inputs = inCh_ > 0 ? &ib : nullptr;
	pd.outputs = &ob;
	if (d.inbox.any.load(std::memory_order_relaxed))
	{
		// 편집 창에서 바뀐 값 (편집 도구에서만 — 여기서 할당해도 됨)
		std::lock_guard<std::mutex> lk(d.inbox.m);
		for (auto& e : d.inbox.items)
		{
			Queue* q = nullptr;
			for (auto* x : d.changes->queues)
				if (x->id == e.first)
					q = x;
			if (!q)
			{
				q = new Queue();
				q->id = e.first;
				d.changes->queues.push_back(q);
			}
			q->value = e.second;
		}
		d.inbox.items.clear();
		d.inbox.any = false;
		d.sendPending = true;
	}
	d.changes->active = d.sendPending ? static_cast<int32>(d.changes->queues.size()) : 0;
	pd.inputParameterChanges = d.changes;
	d.outChanges->active = 0;
	pd.outputParameterChanges = d.outChanges;
	pd.inputEvents = d.events;
	pd.outputEvents = nullptr;
	pd.processContext = &d.ctx;
	bool processed = false;
	IAudioProcessor* proc = d.proc;
	if (!GuardedCall([&] { processed = proc->process(pd) == kResultOk; }, Who()))
		MarkCrashed();
	if (!processed)
	{
		// 한 번 실패(예외)하면 끔 — kResultFalse 도 실패로 봄
		failed_ = true;
		passThrough();
		return;
	}
	d.sendPending = false;
	d.ctx.projectTimeSamples += frames;
}

bool Vst3Plugin::HasEditor()
{
	Impl& d = *d_;
	if (!d.ctrl)
		return false;
	IPlugView* v = d.ctrl->createView(ViewType::kEditor);
	if (!v)
		return false;
	bool ok = v->isPlatformTypeSupported(kPlatformTypeHWND) == kResultTrue;
	v->release();
	return ok;
}

bool Vst3Plugin::OpenEditor(void* parent, int& w, int& h)
{
	Impl& d = *d_;
	if (!d.ctrl || d.view)
		return false;
	d.view = d.ctrl->createView(ViewType::kEditor);
	if (!d.view)
		return false;
	if (d.view->isPlatformTypeSupported(kPlatformTypeHWND) != kResultTrue)
	{
		d.view->release();
		d.view = nullptr;
		return false;
	}
	d.frame = new Frame();
	d.frame->resize = &onResize;
	d.view->setFrame(d.frame);
	ViewRect r;
	if (d.view->getSize(&r) == kResultOk)
	{
		w = r.getWidth();
		h = r.getHeight();
	}
	if (d.view->attached(parent, kPlatformTypeHWND) != kResultOk)
	{
		d.view->setFrame(nullptr);
		d.view->release();
		d.view = nullptr;
		return false;
	}
	if (d.view->getSize(&r) == kResultOk)   // 붙인 뒤 크기가 바뀌는 플러그인도 있음
	{
		w = r.getWidth();
		h = r.getHeight();
	}
	return true;
}

void Vst3Plugin::CloseEditor()
{
	Impl& d = *d_;
	if (d.view)
	{
		d.view->removed();
		d.view->setFrame(nullptr);
		d.view->release();
		d.view = nullptr;
	}
	if (d.frame)
	{
		d.frame->release();
		d.frame = nullptr;
	}
}
}  // namespace ddk
