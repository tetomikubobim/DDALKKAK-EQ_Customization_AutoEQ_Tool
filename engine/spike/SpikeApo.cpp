// 딸깍EQ 엔진 0단계 확인용 최소 APO.
// 하는 일: 들어온 소리에 게인만 곱함 (기본 -6 dB). 게인은 아래 파일에서 읽고, 파일이 바뀌면 바로 반영.
//   C:\ProgramData\DDALKKAK_EQ\spike_gain.txt   (예: "-6", 숫자 하나, dB)
// 확인할 것: (1) audiodg 가 서명 안 된 이 DLL 을 불러오는가 (2) 소리가 실제로 바뀌는가 (3) 파일 변경이 끊김 없이 반영되는가
#include <windows.h>
#include <objbase.h>
#include <olectl.h>
#include <mmreg.h>
#include <audioenginebaseapo.h>
#include <baseaudioprocessingobject.h>

#include <atomic>
#include <cmath>
#include <cstdio>
#include <new>

// {7EE3EE74-4216-40C4-85B1-032B396E5580} 믹스 전 (SFX/LFX)
static const CLSID CLSID_SpikePreMix =
	{0x7ee3ee74, 0x4216, 0x40c4, {0x85, 0xb1, 0x03, 0x2b, 0x39, 0x6e, 0x55, 0x80}};
// {720AC5BB-21D6-4E6D-BE02-EFEBBF64B9F6} 믹스 후 (MFX/GFX)
static const CLSID CLSID_SpikePostMix =
	{0x720ac5bb, 0x21d6, 0x4e6d, {0xbe, 0x02, 0xef, 0xeb, 0xbf, 0x64, 0xb9, 0xf6}};

static HMODULE g_module = nullptr;
static std::atomic<long> g_objects{0};
static std::atomic<long> g_locks{0};

static const wchar_t kGainDir[] = L"C:\\ProgramData\\DDALKKAK_EQ";
static const wchar_t kGainFile[] = L"C:\\ProgramData\\DDALKKAK_EQ\\spike_gain.txt";

static APO_REG_PROPERTIES MakeProps(const CLSID& clsid, const wchar_t* name)
{
	APO_REG_PROPERTIES p = {};
	p.clsid = clsid;
	p.Flags = (APO_FLAG)(APO_FLAG_SAMPLESPERFRAME_MUST_MATCH | APO_FLAG_FRAMESPERSECOND_MUST_MATCH |
		APO_FLAG_BITSPERSAMPLE_MUST_MATCH | APO_FLAG_INPLACE);
	wcscpy_s(p.szFriendlyName, name);
	wcscpy_s(p.szCopyrightInfo, L"DDALKKAK EQ");
	p.u32MajorVersion = 0;
	p.u32MinorVersion = 1;
	p.u32MinInputConnections = 1;
	p.u32MaxInputConnections = 1;
	p.u32MinOutputConnections = 1;
	p.u32MaxOutputConnections = 1;
	p.u32MaxInstances = 0xffffffff;
	p.u32NumAPOInterfaces = 1;
	p.iidAPOInterfaceList[0] = __uuidof(IAudioProcessingObject);
	return p;
}

static APO_REG_PROPERTIES g_propsPre = MakeProps(CLSID_SpikePreMix, L"DDALKKAK EQ Spike (pre-mix)");
static APO_REG_PROPERTIES g_propsPost = MakeProps(CLSID_SpikePostMix, L"DDALKKAK EQ Spike (post-mix)");

// ---------- 게인 파일 감시 (오디오 스레드 밖) ----------
class GainWatcher
{
public:
	std::atomic<float> linear{0.5f};

	void Start()
	{
		Load();
		stop_ = CreateEventW(nullptr, TRUE, FALSE, nullptr);
		thread_ = CreateThread(nullptr, 0, &GainWatcher::Run, this, 0, nullptr);
	}
	void Stop()
	{
		if (thread_)
		{
			SetEvent(stop_);
			WaitForSingleObject(thread_, 2000);
			CloseHandle(thread_);
			thread_ = nullptr;
		}
		if (stop_)
		{
			CloseHandle(stop_);
			stop_ = nullptr;
		}
	}

private:
	HANDLE thread_ = nullptr;
	HANDLE stop_ = nullptr;

	void Load()
	{
		float db = -6.0f;
		FILE* f = nullptr;
		if (_wfopen_s(&f, kGainFile, L"r") == 0 && f)
		{
			float v;
			if (fscanf_s(f, "%f", &v) == 1 && std::isfinite(v))
				db = v < -60.0f ? -60.0f : (v > 0.0f ? 0.0f : v);   // 확인용이라 키우지는 않음 (귀 보호)
			fclose(f);
		}
		linear.store(std::pow(10.0f, db / 20.0f), std::memory_order_relaxed);
	}

	static DWORD WINAPI Run(LPVOID self)
	{
		auto* w = static_cast<GainWatcher*>(self);
		HANDLE change = INVALID_HANDLE_VALUE;
		while (true)
		{
			if (change == INVALID_HANDLE_VALUE)
				change = FindFirstChangeNotificationW(kGainDir, FALSE,
					FILE_NOTIFY_CHANGE_LAST_WRITE | FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_SIZE);
			HANDLE hs[2] = {w->stop_, change};
			DWORD n = change == INVALID_HANDLE_VALUE ? 1 : 2;
			DWORD r = WaitForMultipleObjects(n, hs, FALSE, change == INVALID_HANDLE_VALUE ? 1000 : INFINITE);
			if (r == WAIT_OBJECT_0)
				break;
			Sleep(30);   // 편집기가 파일을 다 쓸 때까지 잠깐
			w->Load();
			if (change != INVALID_HANDLE_VALUE)
				FindNextChangeNotification(change);
		}
		if (change != INVALID_HANDLE_VALUE)
			FindCloseChangeNotification(change);
		return 0;
	}
};

// ---------- APO ----------
struct INonDelegatingUnknown
{
	virtual HRESULT STDMETHODCALLTYPE NDQueryInterface(REFIID iid, void** ppv) = 0;
	virtual ULONG STDMETHODCALLTYPE NDAddRef() = 0;
	virtual ULONG STDMETHODCALLTYPE NDRelease() = 0;
};

class SpikeApo : public CBaseAudioProcessingObject, public IAudioSystemEffects, public INonDelegatingUnknown
{
public:
	SpikeApo(IUnknown* outer, const APO_REG_PROPERTIES* props)
		: CBaseAudioProcessingObject(props)
	{
		outer_ = outer ? outer : reinterpret_cast<IUnknown*>(static_cast<INonDelegatingUnknown*>(this));
		g_objects++;
		gain_.Start();
	}
	virtual ~SpikeApo()
	{
		gain_.Stop();
		g_objects--;
	}

	// IUnknown (바깥 객체로 넘김 — 오디오 엔진이 집합(aggregation)으로 만들 수 있음)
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

	// 시스템 효과 APO 는 APOInitSystemEffects(2/3) 구조체를 받음 — 크기만 보고 받아들임
	STDMETHODIMP Initialize(UINT32 cbDataSize, BYTE* pbyData) override
	{
		if (cbDataSize > 0 && pbyData == nullptr)
			return E_POINTER;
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
		channels_ = GetSamplesPerFrame();
		return S_OK;
	}

	STDMETHODIMP_(void) APOProcess(UINT32 nIn, APO_CONNECTION_PROPERTY** in, UINT32 nOut,
		APO_CONNECTION_PROPERTY** out) override
	{
		if (nIn < 1 || nOut < 1)
			return;
		APO_CONNECTION_PROPERTY* ip = in[0];
		APO_CONNECTION_PROPERTY* op = out[0];
		const UINT32 frames = ip->u32ValidFrameCount;
		if (ip->u32BufferFlags == BUFFER_SILENT)
		{
			op->u32ValidFrameCount = frames;
			op->u32BufferFlags = BUFFER_SILENT;
			return;
		}
		const float g = gain_.linear.load(std::memory_order_relaxed);
		const float* src = reinterpret_cast<const float*>(ip->pBuffer);
		float* dst = reinterpret_cast<float*>(op->pBuffer);
		const UINT32 n = frames * channels_;
		for (UINT32 i = 0; i < n; i++)
			dst[i] = src[i] * g;
		op->u32ValidFrameCount = frames;
		op->u32BufferFlags = BUFFER_VALID;
	}

private:
	IUnknown* outer_;
	LONG ref_ = 1;
	UINT32 channels_ = 2;
	GainWatcher gain_;
};

// ---------- 클래스 팩토리 ----------
class Factory : public IClassFactory
{
public:
	explicit Factory(const APO_REG_PROPERTIES* props) : props_(props) {}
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
		auto* apo = new (std::nothrow) SpikeApo(outer, props_);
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
	LONG ref_ = 1;
};

// ---------- DLL 진입점 ----------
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
	const APO_REG_PROPERTIES* props = nullptr;
	if (clsid == CLSID_SpikePreMix)
		props = &g_propsPre;
	else if (clsid == CLSID_SpikePostMix)
		props = &g_propsPost;
	else
		return CLASS_E_CLASSNOTAVAILABLE;
	auto* f = new (std::nothrow) Factory(props);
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
	RegSetValueExW(k, nullptr, 0, REG_SZ, (const BYTE*)name, (DWORD)((wcslen(name) + 1) * sizeof(wchar_t)));
	HKEY s;
	LSTATUS st = RegCreateKeyExW(k, L"InprocServer32", 0, nullptr, 0, KEY_WRITE, nullptr, &s, nullptr);
	if (st == ERROR_SUCCESS)
	{
		RegSetValueExW(s, nullptr, 0, REG_SZ, (const BYTE*)path, (DWORD)((wcslen(path) + 1) * sizeof(wchar_t)));
		static const wchar_t tm[] = L"Both";
		RegSetValueExW(s, L"ThreadingModel", 0, REG_SZ, (const BYTE*)tm, sizeof(tm));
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
	HRESULT hr = RegisterClsid(CLSID_SpikePreMix, g_propsPre.szFriendlyName);
	if (SUCCEEDED(hr))
		hr = RegisterClsid(CLSID_SpikePostMix, g_propsPost.szFriendlyName);
	if (SUCCEEDED(hr))
		hr = RegisterAPO(&g_propsPre);
	if (SUCCEEDED(hr))
		hr = RegisterAPO(&g_propsPost);
	return hr;
}

STDAPI DllUnregisterServer()
{
	UnregisterAPO(CLSID_SpikePreMix);
	UnregisterAPO(CLSID_SpikePostMix);
	UnregisterClsid(CLSID_SpikePreMix);
	UnregisterClsid(CLSID_SpikePostMix);
	return S_OK;
}
