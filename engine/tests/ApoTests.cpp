// 엔진 DLL 을 시스템에 등록하지 않고 직접 불러 확인:
// 장치 정보 → 설정 읽기 → 처리 → 설정 파일 변경 시 크로스페이드로 새 설정 → 상태 파일 → 해제
#include <windows.h>
#include <mmreg.h>
#include <ks.h>
#include <ksmedia.h>
#include <propsys.h>
#include <audioenginebaseapo.h>
#include <audiomediatype.h>

#include <cmath>
#include <cstdio>
#include <string>
#include <vector>

static const CLSID CLSID_Pre = {0x0079f899, 0x7e0b, 0x43d1, {0x87, 0xcb, 0x7b, 0xe6, 0x4d, 0xcc, 0x14, 0xb8}};
static const CLSID CLSID_Post = {0x0471ea9b, 0x0bf1, 0x4501, {0x8c, 0x36, 0x1e, 0x70, 0x71, 0x87, 0x7a, 0xa0}};

static int g_fail = 0, g_pass = 0;
static void Check(bool ok, const wchar_t* what)
{
	if (ok)
		g_pass++;
	else
		g_fail++, wprintf(L"  FAIL: %s\n", what);
}

// 장치 속성 흉내
class FakeStore : public IPropertyStore
{
public:
	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		if (iid == __uuidof(IUnknown) || iid == __uuidof(IPropertyStore))
		{
			*ppv = this;
			return S_OK;
		}
		*ppv = nullptr;
		return E_NOINTERFACE;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return 2; }
	STDMETHODIMP_(ULONG) Release() override { return 1; }
	STDMETHODIMP GetCount(DWORD* n) override
	{
		*n = 0;
		return S_OK;
	}
	STDMETHODIMP GetAt(DWORD, PROPERTYKEY*) override { return E_NOTIMPL; }
	STDMETHODIMP GetValue(REFPROPERTYKEY key, PROPVARIANT* v) override
	{
		PropVariantInit(v);
		const wchar_t* s = nullptr;
		if (key.pid == 4 && key.fmtid.Data1 == 0x1da5d803)
			s = L"{11111111-2222-3333-4444-555555555555}";
		else if (key.pid == 2 && key.fmtid.Data1 == 0xa45c254e)
			s = L"Speakers";
		else if (key.pid == 2 && key.fmtid.Data1 == 0x026e516e)
			s = L"Test DAC";
		if (!s)
			return S_OK;
		size_t bytes = (wcslen(s) + 1) * sizeof(wchar_t);
		v->vt = VT_LPWSTR;
		v->pwszVal = static_cast<wchar_t*>(CoTaskMemAlloc(bytes));
		memcpy(v->pwszVal, s, bytes);
		return S_OK;
	}
	STDMETHODIMP SetValue(REFPROPERTYKEY, REFPROPVARIANT) override { return E_NOTIMPL; }
	STDMETHODIMP Commit() override { return E_NOTIMPL; }
};

static void WriteFile(const std::wstring& path, const char* text)
{
	// 엔진이 반쯤 쓴 파일을 읽지 않게: 임시 파일에 쓰고 바꿔치기
	std::wstring tmp = path + L".new";
	FILE* f = nullptr;
	_wfopen_s(&f, tmp.c_str(), L"wb");
	fputs(text, f);
	fclose(f);
	MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING);
}

struct Apo
{
	IAudioProcessingObject* apo = nullptr;
	IAudioProcessingObjectConfiguration* cfg = nullptr;
	IAudioProcessingObjectRT* rt = nullptr;
	IAudioMediaType* mt = nullptr;
	std::vector<float> buf;
	UINT32 frames = 480;
	int ch = 2;

	bool Create(HMODULE m, const CLSID& clsid, FakeStore* store)
	{
		auto get = reinterpret_cast<HRESULT(STDAPICALLTYPE*)(REFCLSID, REFIID, void**)>(GetProcAddress(m, "DllGetClassObject"));
		IClassFactory* f = nullptr;
		if (FAILED(get(clsid, __uuidof(IClassFactory), reinterpret_cast<void**>(&f))))
			return false;
		HRESULT hr = f->CreateInstance(nullptr, __uuidof(IAudioProcessingObject), reinterpret_cast<void**>(&apo));
		f->Release();
		if (FAILED(hr))
			return false;
		APOInitSystemEffects2 init = {};
		init.APOInit.cbSize = sizeof(init);
		init.APOInit.clsid = clsid;
		init.pAPOEndpointProperties = store;
		if (FAILED(apo->Initialize(sizeof(init), reinterpret_cast<BYTE*>(&init))))
			return false;
		UNCOMPRESSEDAUDIOFORMAT u = {};
		u.guidFormatType = KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
		u.dwSamplesPerFrame = ch;
		u.dwBytesPerSampleContainer = 4;
		u.dwValidBitsPerSample = 32;
		u.fFramesPerSecond = 48000.0f;
		u.dwChannelMask = KSAUDIO_SPEAKER_STEREO;
		if (FAILED(CreateAudioMediaTypeFromUncompressedAudioFormat(&u, &mt)))
			return false;
		buf.assign(static_cast<size_t>(frames) * ch, 0.0f);
		APO_CONNECTION_DESCRIPTOR d = {};
		d.Type = APO_CONNECTION_BUFFER_TYPE_EXTERNAL;
		d.pBuffer = reinterpret_cast<UINT_PTR>(buf.data());
		d.u32MaxFrameCount = frames;
		d.pFormat = mt;
		d.u32Signature = APO_CONNECTION_DESCRIPTOR_SIGNATURE;
		APO_CONNECTION_DESCRIPTOR* ins[1] = {&d};
		APO_CONNECTION_DESCRIPTOR* outs[1] = {&d};
		apo->QueryInterface(__uuidof(IAudioProcessingObjectConfiguration), reinterpret_cast<void**>(&cfg));
		apo->QueryInterface(__uuidof(IAudioProcessingObjectRT), reinterpret_cast<void**>(&rt));
		return cfg && rt && SUCCEEDED(cfg->LockForProcess(1, ins, 1, outs));
	}

	// 0.5 로 채운 블록을 처리하고 첫 샘플을 돌려줌
	float Block(float value = 0.5f)
	{
		for (auto& v : buf)
			v = value;
		APO_CONNECTION_PROPERTY p = {};
		p.pBuffer = reinterpret_cast<UINT_PTR>(buf.data());
		p.u32ValidFrameCount = frames;
		p.u32BufferFlags = BUFFER_VALID;
		p.u32Signature = APO_CONNECTION_PROPERTY_SIGNATURE;
		APO_CONNECTION_PROPERTY* ps[1] = {&p};
		rt->APOProcess(1, ps, 1, ps);
		return buf[0];
	}

	void Destroy()
	{
		if (cfg)
			cfg->UnlockForProcess(), cfg->Release();
		if (rt)
			rt->Release();
		if (mt)
			mt->Release();
		if (apo)
			apo->Release();
		cfg = nullptr, rt = nullptr, mt = nullptr, apo = nullptr;
	}
};

int wmain(int argc, wchar_t** argv)
{
	const wchar_t* dll = argc > 1 ? argv[1] : L"out\\DdalkkakEngine.dll";
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	std::wstring dir = std::wstring(tmp) + L"ddk_apo_test";
	CreateDirectoryW(dir.c_str(), nullptr);
	std::wstring config = dir + L"\\config.txt";
	std::wstring status = dir + L"\\status";
	DeleteFileW(config.c_str());
	SetEnvironmentVariableW(L"DDK_CONFIG_PATH", config.c_str());
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", status.c_str());
	WriteFile(config, "# test\nPreamp: -6.0206 dB\nInclude: more.txt\n");
	WriteFile(dir + L"\\more.txt", "Channel: R\nPreamp: -6.0206 dB\n");

	CoInitializeEx(nullptr, COINIT_MULTITHREADED);
	HMODULE m = LoadLibraryW(dll);
	if (!m)
	{
		wprintf(L"FAIL LoadLibrary %lu\n", GetLastError());
		return 1;
	}
	FakeStore store;
	Apo post;
	Check(post.Create(m, CLSID_Post, &store), L"create + initialize + lock (post-mix)");
	float l = post.Block();
	float r = post.buf[1];
	Check(std::fabs(l - 0.25f) < 1e-4f && std::fabs(r - 0.125f) < 1e-4f, L"config + include applied (L -6 dB, R -12 dB)");

	// 상태 파일
	std::wstring statusFile = status + L"\\11111111-2222-3333-4444-555555555555_post-mix.txt";
	FILE* f = nullptr;
	std::string st;
	if (_wfopen_s(&f, statusFile.c_str(), L"rb") == 0 && f)
	{
		char b[4096];
		size_t n = fread(b, 1, sizeof(b), f);
		st.assign(b, n);
		fclose(f);
	}
	Check(st.find("device=Test DAC") != std::string::npos && st.find("errors=0") != std::string::npos,
		L"status file names the device and reports no errors");

	// 설정 바꾸기 → 크로스페이드로 새 값
	WriteFile(config, "Preamp: 0 dB\n");
	std::vector<float> seen;
	DWORD t0 = GetTickCount();
	while (GetTickCount() - t0 < 5000)
	{
		seen.push_back(post.Block());
		if (std::fabs(seen.back() - 0.5f) < 1e-5f)
			break;
		Sleep(10);
	}
	Check(std::fabs(seen.back() - 0.5f) < 1e-5f, L"config change is picked up while playing");
	bool monotonic = true;
	for (size_t i = 1; i < seen.size(); i++)
		monotonic = monotonic && seen[i] >= seen[i - 1] - 1e-6f;
	Check(monotonic, L"switch ramps without jumping back");
	// 크로스페이드 확인: 0.25 와 0.5 사이 값이 한 블록에 이어짐
	{
		WriteFile(config, "Preamp: -6.0206 dB\n");
		bool fadeSeen = false;
		t0 = GetTickCount();
		while (GetTickCount() - t0 < 5000)
		{
			post.Block();
			float first = post.buf[0], last = post.buf[post.buf.size() - 2];
			if (first > 0.26f && first < 0.49f)
				fadeSeen = true;
			if (std::fabs(last - 0.25f) < 1e-5f && std::fabs(first - 0.25f) < 1e-5f)
				break;
			if (first > last + 1e-6f)
				fadeSeen = true;
			Sleep(10);
		}
		Check(fadeSeen, L"crossfade between old and new settings");
	}
	// 오류가 있는 설정: 진단 + 나머지는 적용
	WriteFile(config, "Filter: ON PK Fc 1000 Hz Gain 3 dB\nPreamp: -6.0206 dB\n");
	t0 = GetTickCount();
	bool errSeen = false;
	while (GetTickCount() - t0 < 5000 && !errSeen)
	{
		post.Block();
		Sleep(20);
		f = nullptr;
		if (_wfopen_s(&f, statusFile.c_str(), L"rb") == 0 && f)
		{
			char b[4096];
			size_t n = fread(b, 1, sizeof(b), f);
			fclose(f);
			errSeen = std::string(b, n).find("errors=1") != std::string::npos;
		}
	}
	Check(errSeen, L"status file reports a broken line");

	// 레지스트리: readRegDWORD 로 읽은 값이 바뀌면 다시 읽음 (설정 파일은 그대로)
	{
		const wchar_t* sub = L"Software\\DDALKKAK_EQ_Test";
		HKEY k = nullptr;
		RegCreateKeyExW(HKEY_CURRENT_USER, sub, 0, nullptr, 0, KEY_SET_VALUE, nullptr, &k, nullptr);
		DWORD one = 6;
		RegSetValueExW(k, L"Cut", 0, REG_DWORD, reinterpret_cast<const BYTE*>(&one), sizeof(one));
		WriteFile(config, "Eval: cut = readRegDWORD(\"HKCU\\\\Software\\\\DDALKKAK_EQ_Test\", \"Cut\")\nPreamp: `-cut*1.0034` dB\n");
		auto waitFor = [&](float want) {
			DWORD s0 = GetTickCount();
			float got = 0;
			while (GetTickCount() - s0 < 5000)
			{
				got = post.Block();
				if (std::fabs(got - want) < 2e-3f)
					return true;
				Sleep(10);
			}
			wprintf(L"    (got %f, want %f)\n", got, want);
			return false;
		};
		Check(waitFor(0.25f), L"readRegDWORD value used (-6 dB)");
		Sleep(300);
		DWORD twelve = 12;
		RegSetValueExW(k, L"Cut", 0, REG_DWORD, reinterpret_cast<const BYTE*>(&twelve), sizeof(twelve));
		Check(waitFor(0.125f), L"registry change is picked up without touching the config file (-12 dB)");
		RegCloseKey(k);
		RegDeleteTreeW(HKEY_CURRENT_USER, sub);
		// 없는 키: 생기면 다시 읽음
		WriteFile(config, "Eval: cut = readRegDWORD(\"HKCU\\\\Software\\\\DDALKKAK_EQ_Test2\", \"Cut\")\nPreamp: `-cut*1.0034` dB\n");
		Check(waitFor(0.5f), L"missing registry key reads as 0");
		Sleep(300);
		RegCreateKeyExW(HKEY_CURRENT_USER, L"Software\\DDALKKAK_EQ_Test2", 0, nullptr, 0, KEY_SET_VALUE, nullptr, &k, nullptr);
		RegSetValueExW(k, L"Cut", 0, REG_DWORD, reinterpret_cast<const BYTE*>(&one), sizeof(one));
		RegCloseKey(k);
		Check(waitFor(0.25f), L"registry key that appears later is picked up");
		RegDeleteTreeW(HKEY_CURRENT_USER, L"Software\\DDALKKAK_EQ_Test2");
	}

	// 믹스 전: 기본 Stage 는 post-mix 라 통과
	Apo pre;
	Check(pre.Create(m, CLSID_Pre, &store), L"create pre-mix");
	Check(std::fabs(pre.Block() - 0.5f) < 1e-6f, L"pre-mix passes through by default (Stage)");
	WriteFile(config, "Stage: pre-mix\nPreamp: -6.0206 dB\n");
	t0 = GetTickCount();
	float v = 0;
	while (GetTickCount() - t0 < 5000)
	{
		v = pre.Block();
		if (std::fabs(v - 0.25f) < 1e-4f)
			break;
		Sleep(10);
	}
	Check(std::fabs(v - 0.25f) < 1e-4f, L"Stage: pre-mix applies in the pre-mix instance");

	// 조용한 블록: 지연 꼬리는 끝까지 나오고, 다 나오면 조용히
	{
		auto silent = [&](UINT32& flags) {
			for (auto& x : post.buf)
				x = 123.0f;   // 조용한 블록의 내용은 쓰레기일 수 있음 (읽으면 안 됨)
			APO_CONNECTION_PROPERTY p = {};
			p.pBuffer = reinterpret_cast<UINT_PTR>(post.buf.data());
			p.u32ValidFrameCount = post.frames;
			p.u32BufferFlags = BUFFER_SILENT;
			p.u32Signature = APO_CONNECTION_PROPERTY_SIGNATURE;
			APO_CONNECTION_PROPERTY* ps[1] = {&p};
			post.rt->APOProcess(1, ps, 1, ps);
			flags = p.u32BufferFlags;
		};
		// 앞 단계 설정(통과)을 먼저 다 받아 둠 — 아직 안 가져간 엔진 교체가 아래 감지를 속이지 않게
		Sleep(400);
		for (int k = 0; k < 6; k++)
			post.Block();
		WriteFile(config, "Delay: 200 samples\n");
		t0 = GetTickCount();
		bool switched = false;
		while (GetTickCount() - t0 < 5000 && !switched)   // 새 설정이 들어오면 첫 샘플이 지연 때문에 줄어듦
		{
			post.Block();
			switched = post.buf[2 * 100] < 0.49f;   // 크로스페이드는 옛 엔진에서 시작하므로 블록 가운데를 봄
			Sleep(5);
		}
		for (int k = 0; k < 4; k++)   // 크로스페이드(20 ms) 끝내기
			post.Block();
		int quiet = switched ? 4 : 0;
		post.Block();   // 지연 줄에 0.5 가 찬 상태
		UINT32 flags = 0;
		silent(flags);
		bool tail = flags == BUFFER_VALID && post.buf[0] == 0.5f && post.buf[2 * 199] == 0.5f && post.buf[2 * 200] == 0.0f &&
			post.buf[2 * 479 + 1] == 0.0f;
		Check(quiet >= 4 && tail, L"delay tail rings out through a silent buffer");
		silent(flags);
		Check(flags == BUFFER_SILENT, L"silent buffers stay silent once the tail is out");
	}

	// 느린 VST3 플러그인: 소리는 바로 (통과), 준비되면 적용
	{
		wchar_t exe[MAX_PATH];
		GetModuleFileNameW(nullptr, exe, MAX_PATH);
		std::wstring plug = exe;
		plug = plug.substr(0, plug.find_last_of(L'\\')) + L"\\DdkTestGain.vst3";
		std::string u8;
		for (wchar_t c : plug)
			u8 += static_cast<char>(c);   // 경로는 ASCII (out 폴더)
		// 게인 0.5: float 0.5 = 00 00 00 3F, 모드 0
		WriteFile(config, ("VSTPlugin: Library \"" + u8 + "\" ChunkData \"AAAAPwAAAAA=\"\n").c_str());
		SetEnvironmentVariableW(L"DDK_TEST_SLOW_MS", L"2500");
		DWORD start = GetTickCount();
		Apo slow;
		bool created = slow.Create(m, CLSID_Post, &store);
		DWORD took = GetTickCount() - start;
		float first = slow.Block();
		float v2 = 0;
		t0 = GetTickCount();
		while (GetTickCount() - t0 < 8000)
		{
			slow.Block();
			v2 = slow.buf[2 * 400];   // 크로스페이드 끝 쪽
			if (std::fabs(v2 - 0.25f) < 1e-5f)
				break;
			Sleep(20);
		}
		SetEnvironmentVariableW(L"DDK_TEST_SLOW_MS", nullptr);
		Check(created && took < 2500 && std::fabs(first - 0.5f) < 1e-6f, L"slow plug-in does not block stream start (passes through)");
		Check(std::fabs(v2 - 0.25f) < 1e-5f, L"slow plug-in is applied once loaded");
		slow.Destroy();
	}

	post.Destroy();
	pre.Destroy();
	auto canUnload = reinterpret_cast<HRESULT(STDAPICALLTYPE*)()>(GetProcAddress(m, "DllCanUnloadNow"));
	Check(canUnload() == S_OK, L"DLL can unload after release");
	wprintf(L"%d passed, %d failed\n", g_pass, g_fail);
	return g_fail ? 1 : 0;
}
