// 딸깍EQ 엔진 APO (시스템 효과 APO, 믹스 전 SFX / 믹스 후 MFX).
// 설정: Shared.h 의 ConfigPath() — EqualizerAPO 문법. 바뀌면 끊김 없이 다시 읽음.
#include <windows.h>
#include <objbase.h>
#include <olectl.h>
#include <mmreg.h>
#include <ks.h>
#include <ksmedia.h>
#include <propsys.h>
#include <audioenginebaseapo.h>
#include <baseaudioprocessingobject.h>

#include "EngineHost.h"
#include "Shared.h"

#include <atomic>
#include <new>
#include <string>

using namespace ddk;

static HMODULE g_module = nullptr;
static std::atomic<long> g_objects{0};
static std::atomic<long> g_locks{0};

// 장치 속성 키
static const PROPERTYKEY kPkeyEndpointGuid = {{0x1da5d803, 0xd492, 0x4edd, {0x8c, 0x23, 0xe0, 0xc0, 0xff, 0xee, 0x7f, 0x0e}}, 4};
static const PROPERTYKEY kPkeyDeviceDesc = {{0xa45c254e, 0xdf1c, 0x4efd, {0x80, 0x20, 0x67, 0xd1, 0x46, 0xa8, 0x50, 0xe0}}, 2};
static const PROPERTYKEY kPkeyInterfaceName = {{0x026e516e, 0xb814, 0x414b, {0x83, 0xcd, 0x85, 0x6d, 0x6f, 0xef, 0x48, 0x22}}, 2};

static APO_REG_PROPERTIES MakeProps(const CLSID& clsid, const wchar_t* name)
{
	APO_REG_PROPERTIES p = {};
	p.clsid = clsid;
	p.Flags = static_cast<APO_FLAG>(APO_FLAG_SAMPLESPERFRAME_MUST_MATCH | APO_FLAG_FRAMESPERSECOND_MUST_MATCH |
		APO_FLAG_BITSPERSAMPLE_MUST_MATCH | APO_FLAG_INPLACE);
	wcscpy_s(p.szFriendlyName, name);
	wcscpy_s(p.szCopyrightInfo, L"DDALKKAK EQ");
	p.u32MajorVersion = 2;
	p.u32MinorVersion = 0;
	p.u32MinInputConnections = 1;
	p.u32MaxInputConnections = 1;
	p.u32MinOutputConnections = 1;
	p.u32MaxOutputConnections = 1;
	p.u32MaxInstances = 0xffffffff;
	p.u32NumAPOInterfaces = 1;
	p.iidAPOInterfaceList[0] = __uuidof(IAudioProcessingObject);
	return p;
}

static APO_REG_PROPERTIES g_propsPre = MakeProps(CLSID_DdkPreMix, L"DDALKKAK EQ (pre-mix)");
static APO_REG_PROPERTIES g_propsPost = MakeProps(CLSID_DdkPostMix, L"DDALKKAK EQ (post-mix)");

static std::wstring ReadStringProp(IPropertyStore* store, const PROPERTYKEY& key)
{
	if (!store)
		return {};
	PROPVARIANT v;
	PropVariantInit(&v);
	std::wstring r;
	if (SUCCEEDED(store->GetValue(key, &v)) && v.vt == VT_LPWSTR && v.pwszVal)
		r = v.pwszVal;
	PropVariantClear(&v);
	return r;
}

struct INonDelegatingUnknown
{
	virtual HRESULT STDMETHODCALLTYPE NDQueryInterface(REFIID iid, void** ppv) = 0;
	virtual ULONG STDMETHODCALLTYPE NDAddRef() = 0;
	virtual ULONG STDMETHODCALLTYPE NDRelease() = 0;
};

class DdkApo : public CBaseAudioProcessingObject, public IAudioSystemEffects, public INonDelegatingUnknown
{
public:
	DdkApo(IUnknown* outer, const APO_REG_PROPERTIES* props, bool preMix)
		: CBaseAudioProcessingObject(props), preMix_(preMix)
	{
		outer_ = outer ? outer : reinterpret_cast<IUnknown*>(static_cast<INonDelegatingUnknown*>(this));
		g_objects++;
	}
	virtual ~DdkApo()
	{
		host_.Stop();
		g_objects--;
	}

	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override { return outer_->QueryInterface(iid, ppv); }
	STDMETHODIMP_(ULONG) AddRef() override { return outer_->AddRef(); }
	STDMETHODIMP_(ULONG) Release() override { return outer_->Release(); }

	HRESULT STDMETHODCALLTYPE NDQueryInterface(REFIID iid, void** ppv) override
	{
		if (!ppv)
			return E_POINTER;
		*ppv = nullptr;
		if (iid == __uuidof(IUnknown))
			*ppv = static_cast<INonDelegatingUnknown*>(this);
		else if (iid == __uuidof(IAudioProcessingObject))
			*ppv = static_cast<IAudioProcessingObject*>(this);
		else if (iid == __uuidof(IAudioProcessingObjectRT))
			*ppv = static_cast<IAudioProcessingObjectRT*>(this);
		else if (iid == __uuidof(IAudioProcessingObjectConfiguration))
			*ppv = static_cast<IAudioProcessingObjectConfiguration*>(this);
		else if (iid == __uuidof(IAudioSystemEffects))
			*ppv = static_cast<IAudioSystemEffects*>(this);
		else
			return E_NOINTERFACE;
		reinterpret_cast<IUnknown*>(*ppv)->AddRef();
		return S_OK;
	}
	ULONG STDMETHODCALLTYPE NDAddRef() override { return InterlockedIncrement(&ref_); }
	ULONG STDMETHODCALLTYPE NDRelease() override
	{
		LONG r = InterlockedDecrement(&ref_);
		if (r == 0)
			delete this;
		return r;
	}

	STDMETHODIMP Initialize(UINT32 cbDataSize, BYTE* pbyData) override
	{
		if (cbDataSize > 0 && pbyData == nullptr)
			return E_POINTER;
		if (cbDataSize >= sizeof(APOInitSystemEffects))
		{
			try
			{
				auto* init = reinterpret_cast<APOInitSystemEffects*>(pbyData);
				IPropertyStore* store = init->pAPOEndpointProperties;
				ctx_.deviceGuid = ReadStringProp(store, kPkeyEndpointGuid);
				ctx_.connectionName = ReadStringProp(store, kPkeyDeviceDesc);
				ctx_.deviceName = ReadStringProp(store, kPkeyInterfaceName);
			}
			catch (...)   // 이름은 상태 표시용이라 못 읽어도 계속
			{
			}
		}
		ctx_.stage = preMix_ ? L"pre-mix" : L"post-mix";
		EnterCriticalSection(&m_CritSec);
		m_bIsInitialized = true;
		LeaveCriticalSection(&m_CritSec);
		return S_OK;
	}

	STDMETHODIMP LockForProcess(UINT32 nIn, APO_CONNECTION_DESCRIPTOR** in, UINT32 nOut,
		APO_CONNECTION_DESCRIPTOR** out) override
	{
		HRESULT hr = CBaseAudioProcessingObject::LockForProcess(nIn, in, nOut, out);
		if (FAILED(hr))
			return hr;
		if (GetBytesPerSampleContainer() != 4)   // 오디오 엔진은 float32 만 넘김
			return APOERR_FORMAT_NOT_SUPPORTED;
		Context ctx = ctx_;
		ctx.inputChannels = ctx.outputChannels = static_cast<int>(GetSamplesPerFrame());
		ctx.sampleRate = GetFramesPerSecond();
		ctx.channelMask = 0;
		if (nIn > 0 && in[0]->pFormat)
		{
			const WAVEFORMATEX* wf = in[0]->pFormat->GetAudioFormat();
			if (wf && wf->wFormatTag == WAVE_FORMAT_EXTENSIBLE && wf->cbSize >= 22)
				ctx.channelMask = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wf)->dwChannelMask;
		}
		if (ctx.channelMask == 0)
			ctx.channelMask = ctx.outputChannels == 2 ? 0x3 : ctx.outputChannels == 6 ? 0x60F
				: ctx.outputChannels == 8 ? 0x63F : 0;
		channels_ = ctx.outputChannels;
		const int maxFrames = nIn > 0 ? static_cast<int>(in[0]->u32MaxFrameCount) : 4096;
		try
		{
			host_.Start(ctx, maxFrames > 0 ? maxFrames : 4096, ConfigPath());
		}
		catch (...)   // 예외가 COM 경계를 넘으면 audiodg 가 죽음 → 엔진 없이 원음으로
		{
			try
			{
				host_.Stop();
			}
			catch (...)
			{
			}
		}
		return S_OK;
	}

	STDMETHODIMP UnlockForProcess() override
	{
		host_.Stop();
		return CBaseAudioProcessingObject::UnlockForProcess();
	}

	STDMETHODIMP_(void) APOProcess(UINT32 nIn, APO_CONNECTION_PROPERTY** in, UINT32 nOut,
		APO_CONNECTION_PROPERTY** out) override
	{
		if (nIn < 1 || nOut < 1)
			return;
		APO_CONNECTION_PROPERTY* ip = in[0];
		APO_CONNECTION_PROPERTY* op = out[0];
		const UINT32 frames = ip->u32ValidFrameCount;
		op->u32ValidFrameCount = frames;
		if (ip->u32BufferFlags == BUFFER_SILENT)
		{
			// 조용한 블록: 리버브·BRIR·지연 꼬리가 남았으면 끝까지 내보내고, 다 나오면 조용히
			op->u32BufferFlags = host_.ProcessSilent(reinterpret_cast<float*>(op->pBuffer), static_cast<int>(frames))
				? BUFFER_VALID
				: BUFFER_SILENT;
			return;
		}
		host_.Process(reinterpret_cast<const float*>(ip->pBuffer), reinterpret_cast<float*>(op->pBuffer),
			static_cast<int>(frames));
		op->u32BufferFlags = BUFFER_VALID;
	}

private:
	IUnknown* outer_;
	LONG ref_ = 1;
	bool preMix_;
	Context ctx_;
	int channels_ = 2;
	EngineHost host_;
};

class Factory : public IClassFactory
{
public:
	Factory(const APO_REG_PROPERTIES* props, bool preMix) : props_(props), preMix_(preMix) {}
	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		if (iid == __uuidof(IUnknown) || iid == __uuidof(IClassFactory))
		{
			*ppv = static_cast<IClassFactory*>(this);
			AddRef();
			return S_OK;
		}
		*ppv = nullptr;
		return E_NOINTERFACE;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return InterlockedIncrement(&ref_); }
	STDMETHODIMP_(ULONG) Release() override
	{
		LONG r = InterlockedDecrement(&ref_);
		if (r == 0)
			delete this;
		return r;
	}
	STDMETHODIMP CreateInstance(IUnknown* outer, REFIID iid, void** ppv) override
	{
		if (!ppv)
			return E_POINTER;
		*ppv = nullptr;
		if (outer && iid != __uuidof(IUnknown))
			return CLASS_E_NOAGGREGATION;
		auto* apo = new (std::nothrow) DdkApo(outer, props_, preMix_);
		if (!apo)
			return E_OUTOFMEMORY;
		HRESULT hr = apo->NDQueryInterface(iid, ppv);
		apo->NDRelease();
		return hr;
	}
	STDMETHODIMP LockServer(BOOL lock) override
	{
		if (lock)
			g_locks++;
		else
			g_locks--;
		return S_OK;
	}

private:
	const APO_REG_PROPERTIES* props_;
	bool preMix_;
	LONG ref_ = 1;
};

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID)
{
	if (reason == DLL_PROCESS_ATTACH)
	{
		g_module = inst;
		DisableThreadLibraryCalls(inst);
	}
	return TRUE;
}

STDAPI DllGetClassObject(REFCLSID clsid, REFIID iid, void** ppv)
{
	Factory* f = nullptr;
	if (clsid == CLSID_DdkPreMix)
		f = new (std::nothrow) Factory(&g_propsPre, true);
	else if (clsid == CLSID_DdkPostMix)
		f = new (std::nothrow) Factory(&g_propsPost, false);
	else
		return CLASS_E_CLASSNOTAVAILABLE;
	if (!f)
		return E_OUTOFMEMORY;
	HRESULT hr = f->QueryInterface(iid, ppv);
	f->Release();
	return hr;
}

STDAPI DllCanUnloadNow()
{
	return (g_objects == 0 && g_locks == 0) ? S_OK : S_FALSE;
}

static HRESULT RegisterClsid(const CLSID& clsid, const wchar_t* name)
{
	wchar_t guid[64], key[128], path[MAX_PATH];
	StringFromGUID2(clsid, guid, 64);
	swprintf_s(key, L"SOFTWARE\\Classes\\CLSID\\%s", guid);
	GetModuleFileNameW(g_module, path, MAX_PATH);
	HKEY k;
	if (RegCreateKeyExW(HKEY_LOCAL_MACHINE, key, 0, nullptr, 0, KEY_WRITE, nullptr, &k, nullptr) != ERROR_SUCCESS)
		return SELFREG_E_CLASS;
	RegSetValueExW(k, nullptr, 0, REG_SZ, reinterpret_cast<const BYTE*>(name), static_cast<DWORD>((wcslen(name) + 1) * sizeof(wchar_t)));
	HKEY s;
	LSTATUS st = RegCreateKeyExW(k, L"InprocServer32", 0, nullptr, 0, KEY_WRITE, nullptr, &s, nullptr);
	if (st == ERROR_SUCCESS)
	{
		RegSetValueExW(s, nullptr, 0, REG_SZ, reinterpret_cast<const BYTE*>(path), static_cast<DWORD>((wcslen(path) + 1) * sizeof(wchar_t)));
		static const wchar_t tm[] = L"Both";
		RegSetValueExW(s, L"ThreadingModel", 0, REG_SZ, reinterpret_cast<const BYTE*>(tm), sizeof(tm));
		RegCloseKey(s);
	}
	RegCloseKey(k);
	return st == ERROR_SUCCESS ? S_OK : SELFREG_E_CLASS;
}

static void UnregisterClsid(const CLSID& clsid)
{
	wchar_t guid[64], key[128];
	StringFromGUID2(clsid, guid, 64);
	swprintf_s(key, L"SOFTWARE\\Classes\\CLSID\\%s", guid);
	RegDeleteTreeW(HKEY_LOCAL_MACHINE, key);
}

STDAPI DllRegisterServer()
{
	HRESULT hr = RegisterClsid(CLSID_DdkPreMix, g_propsPre.szFriendlyName);
	if (SUCCEEDED(hr))
		hr = RegisterClsid(CLSID_DdkPostMix, g_propsPost.szFriendlyName);
	if (SUCCEEDED(hr))
		hr = RegisterAPO(&g_propsPre);
	if (SUCCEEDED(hr))
		hr = RegisterAPO(&g_propsPost);
	return hr;
}

STDAPI DllUnregisterServer()
{
	UnregisterAPO(CLSID_DdkPreMix);
	UnregisterAPO(CLSID_DdkPostMix);
	UnregisterClsid(CLSID_DdkPreMix);
	UnregisterClsid(CLSID_DdkPostMix);
	return S_OK;
}
