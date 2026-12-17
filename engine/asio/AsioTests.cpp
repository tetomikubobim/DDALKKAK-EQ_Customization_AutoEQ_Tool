// SPDX-License-Identifier: GPL-3.0-or-later
// 감싼 ASIO 드라이버 시험: 가짜 드라이버를 감싸서 (실제 장치 · 실제 레지스트리는 안 건드림)
//   AsioTests [DdkAsio.dll 경로]   DLL 을 주면 COM 으로 만드는 것까지 (HKLM 을 이 프로세스 안에서만 HKCU 시험 키로 돌려 둠)
#include "DdkAsio.h"

#include "../apo/AsioReg.h"
#include "../core/Text.h"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

using namespace ddk;

static int g_pass = 0, g_fail = 0;
static void Check(bool ok, const std::wstring& what)
{
	ok ? g_pass++ : g_fail++;
	if (!ok)
		wprintf(L"  FAIL %s\n", what.c_str());
}

// {5C0B0A31-…} 시험용 가짜 드라이버: 입력 2, 출력 4
static const CLSID kFake = {0x5c0b0a31, 0x1111, 0x4222, {0x83, 0x33, 1, 2, 3, 4, 5, 6}};
static LONG g_alive = 0;

struct FakeDriver final : public IASIO
{
	LONG ref = 1;
	ASIOSampleType type = ASIOSTInt32LSB;
	int bytes = 4;
	double rate = 48000;
	bool readyOk = true;
	int readyCalls = 0;
	ASIOCallbacks cb{};
	std::vector<std::vector<uint8_t>> bufs;
	std::vector<ASIOBufferInfo> infos;
	FakeDriver() { g_alive++; }
	~FakeDriver() { g_alive--; }
	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		*ppv = iid == __uuidof(IUnknown) || iid == kFake ? this : nullptr;
		if (!*ppv)
			return E_NOINTERFACE;
		ref++;
		return S_OK;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return static_cast<ULONG>(++ref); }
	STDMETHODIMP_(ULONG) Release() override
	{
		const LONG r = --ref;
		if (!r)
			delete this;
		return static_cast<ULONG>(r);
	}
	ASIOBool init(void*) override { return ASIOTrue; }
	void getDriverName(char* n) override { strcpy_s(n, 32, "Fake"); }
	ASIOInt32 getDriverVersion() override { return 7; }
	void getErrorMessage(char* s) override { strcpy_s(s, 124, "fake"); }
	ASIOError start() override { return ASE_OK; }
	ASIOError stop() override { return ASE_OK; }
	ASIOError getChannels(ASIOInt32* i, ASIOInt32* o) override { return *i = 2, *o = 4, ASE_OK; }
	ASIOError getLatencies(ASIOInt32* i, ASIOInt32* o) override { return *i = 100, *o = 200, ASE_OK; }
	ASIOError getBufferSize(ASIOInt32* a, ASIOInt32* b, ASIOInt32* c, ASIOInt32* d) override { return *a = *b = *c = 256, *d = 0, ASE_OK; }
	ASIOError canSampleRate(ASIOSampleRate) override { return ASE_OK; }
	ASIOError getSampleRate(ASIOSampleRate* r) override { return *r = rate, ASE_OK; }
	ASIOError setSampleRate(ASIOSampleRate r) override { return rate = r, ASE_OK; }
	ASIOError getClockSources(ASIOClockSource*, ASIOInt32* n) override { return *n = 0, ASE_OK; }
	ASIOError setClockSource(ASIOInt32) override { return ASE_OK; }
	ASIOError getSamplePosition(ASIOSamples*, ASIOTimeStamp*) override { return ASE_OK; }
	ASIOError getChannelInfo(ASIOChannelInfo* i) override { return i->type = type, ASE_OK; }
	ASIOError createBuffers(ASIOBufferInfo* b, ASIOInt32 n, ASIOInt32 size, ASIOCallbacks* c) override
	{
		cb = *c;
		bufs.clear();
		infos.assign(b, b + n);
		for (ASIOInt32 i = 0; i < n; i++)
			for (int j = 0; j < 2; j++)
			{
				bufs.emplace_back(static_cast<size_t>(size) * bytes, static_cast<uint8_t>(0xAA));
				b[i].buffers[j] = infos[i].buffers[j] = bufs.back().data();
			}
		return ASE_OK;
	}
	ASIOError disposeBuffers() override { return bufs.clear(), ASE_OK; }
	ASIOError controlPanel() override { return ASE_OK; }
	ASIOError future(ASIOInt32 s, void*) override { return s == kAsioCanTimeInfo ? ASE_SUCCESS : ASE_NotPresent; }
	ASIOError outputReady() override { return readyCalls++, readyOk ? ASE_OK : ASE_NotPresent; }
};

// ---------- 재생 프로그램 흉내 ----------
static const int kN = 256;
static ASIOBufferInfo g_info[4];   // 입력 0, 출력 1 · 0 (순서를 뒤집어), 입력 1
static std::vector<uint8_t> g_write;
static IASIO* g_dev = nullptr;
static int g_ready = 0;   // 0 안 부름, 1 콜백 안에서, 2 나중에
static double g_rateSeen = 0;

static void HostSwitch(ASIOInt32 i, ASIOBool)
{
	if (g_ready == 2)
		return;
	for (int k : {1, 2})
		memcpy(g_info[k].buffers[i], g_write.data(), g_write.size());
	if (g_ready == 1)
		g_dev->outputReady();
}
static void HostRate(ASIOSampleRate r) { g_rateSeen = r; }
static ASIOInt32 HostMessage(ASIOInt32 s, ASIOInt32, void*, double*) { return s == kAsioEngineVersion ? 2 : 0; }

static std::vector<uint8_t> Encode(ASIOSampleType t, double amp)
{
	std::vector<uint8_t> out;
	auto put = [&](const void* p, int n) { out.insert(out.end(), static_cast<const uint8_t*>(p), static_cast<const uint8_t*>(p) + n); };
	for (int i = 0; i < kN; i++)
	{
		const double x = amp * std::sin(2 * 3.14159265358979 * 3 * i / kN);   // 버퍼마다 딱 이어지는 사인
		if (t == ASIOSTFloat32LSB)
		{
			float f = static_cast<float>(x);
			put(&f, 4);
		}
		else if (t == ASIOSTFloat64LSB)
			put(&x, 8);
		else
		{
			const int bits = t == ASIOSTInt16LSB || t == ASIOSTInt32LSB16 ? 16 : t == ASIOSTInt24LSB || t == ASIOSTInt32LSB24 ? 24
				: t == ASIOSTInt32LSB18 ? 18 : t == ASIOSTInt32LSB20 ? 20 : 32;
			const int32_t v = static_cast<int32_t>(std::llround(x * (std::ldexp(1.0, bits - 1) - 1)));
			put(&v, t == ASIOSTInt16LSB ? 2 : t == ASIOSTInt24LSB ? 3 : 4);
		}
	}
	return out;
}

static double Error(ASIOSampleType t, const std::vector<uint8_t>& got, double amp)   // 기대한 사인과의 최대 차이 (LSB 기준 아님, 값)
{
	const std::vector<uint8_t> want = Encode(t, amp);
	const int b = static_cast<int>(want.size()) / kN;
	double worst = 0;
	for (int i = 0; i < kN; i++)
	{
		double g = 0, w = 0;
		const uint8_t *pg = got.data() + i * b, *pw = want.data() + i * b;
		if (t == ASIOSTFloat32LSB)
			g = *reinterpret_cast<const float*>(pg), w = *reinterpret_cast<const float*>(pw);
		else if (t == ASIOSTFloat64LSB)
			g = *reinterpret_cast<const double*>(pg), w = *reinterpret_cast<const double*>(pw);
		else if (b == 2)
			g = *reinterpret_cast<const int16_t*>(pg) / 32768.0, w = *reinterpret_cast<const int16_t*>(pw) / 32768.0;
		else if (b == 3)
		{
			auto v = [](const uint8_t* p) { return (static_cast<int32_t>((p[0] << 8) | (p[1] << 16) | (static_cast<uint32_t>(p[2]) << 24)) >> 8) / 8388608.0; };
			g = v(pg), w = v(pw);
		}
		else
		{
			const double full = std::ldexp(1.0, (t == ASIOSTInt32LSB16 ? 16 : t == ASIOSTInt32LSB18 ? 18 : t == ASIOSTInt32LSB20 ? 20 : t == ASIOSTInt32LSB24 ? 24 : 32) - 1);
			g = *reinterpret_cast<const int32_t*>(pg) / full, w = *reinterpret_cast<const int32_t*>(pw) / full;
		}
		worst = (std::max)(worst, std::fabs(g - w));
	}
	return worst;
}

static std::wstring g_config;
static void Config(const char* text)
{
	FILE* f = nullptr;
	if (_wfopen_s(&f, g_config.c_str(), L"wb") == 0 && f)
		fputs(text, f), fclose(f);
}

static ASIOCallbacks g_hostCb = {HostSwitch, HostRate, HostMessage, nullptr};
static bool Create(IASIO* w)
{
	const bool in[4] = {true, false, false, true};
	const int num[4] = {0, 1, 0, 1};
	for (int i = 0; i < 4; i++)
		g_info[i] = {in[i] ? ASIOTrue : ASIOFalse, num[i], {nullptr, nullptr}};
	return w->createBuffers(g_info, 4, kN, &g_hostCb) == ASE_OK;
}

static void TestWrapper()
{
	wprintf(L"wrapper\n");
	const wchar_t* id = L"{11112222-3333-4444-5555-666677778888}";
	const struct
	{
		ASIOSampleType type;
		int bytes;
		double tol;
	} kinds[] = {{ASIOSTInt16LSB, 2, 1.1 / 32768}, {ASIOSTInt24LSB, 3, 1.5 / 8388608}, {ASIOSTInt32LSB, 4, 1e-7},
		{ASIOSTFloat32LSB, 4, 1e-7}, {ASIOSTFloat64LSB, 8, 1e-7}, {ASIOSTInt32LSB16, 4, 1.1 / 32768},
		{ASIOSTInt32LSB18, 4, 1.1 / 131072}, {ASIOSTInt32LSB20, 4, 1.1 / 524288}, {ASIOSTInt32LSB24, 4, 1.5 / 8388608}};
	for (auto& k : kinds)
	{
		const std::wstring t = L"type " + std::to_wstring(k.type);
		Config("Channel: R\nPreamp: -6.0205999 dB\n");   // 오른쪽만 절반
		auto* real = new FakeDriver;
		real->type = k.type;
		real->bytes = k.bytes;
		IASIO* w = WrapAsio(real, kFake, id, L"Fake");
		g_dev = w;
		g_ready = 0;
		Check(w->init(nullptr) == ASIOTrue && Create(w), t + L": create");
		Check(g_info[0].buffers[0] == real->infos[0].buffers[0] && g_info[1].buffers[0] != real->infos[1].buffers[0],
			t + L": inputs are the driver's own, outputs are ours");
		w->start();
		g_write = Encode(k.type, 0.5);
		for (int i = 0; i < 4; i++)
			real->cb.bufferSwitch(i & 1, ASIOTrue);
		Check(Error(k.type, real->bufs[4], 0.5) <= k.tol, t + L": L unchanged");
		Check(Error(k.type, real->bufs[2], 0.25) <= k.tol, t + L": R halved (channel order by number)");
		// 걸린 게 없으면 받은 바이트 그대로
		Config("# empty\n");
		for (auto& b : g_write)
			b = static_cast<uint8_t>(b * 31 + 7);   // 형식에 안 맞는 값이어도
		bool same = false;
		for (int i = 0; i < 400 && !same; i++)
		{
			Sleep(5);
			real->cb.bufferSwitch(0, ASIOTrue);
			same = memcmp(real->bufs[4].data(), g_write.data(), g_write.size()) == 0 && memcmp(real->bufs[2].data(), g_write.data(), g_write.size()) == 0;
		}
		Check(same, t + L": bit-perfect when nothing is applied");
		w->stop();
		Check(w->disposeBuffers() == ASE_OK, t + L": dispose");
		Check(w->Release() == 0 && g_alive == 0, t + L": released");
	}

	// outputReady 로 나중에 알려 주는 프로그램 · 샘플레이트 바뀜
	Config("Preamp: -6.0205999 dB\n");
	auto* real = new FakeDriver;
	real->type = ASIOSTFloat32LSB;
	IASIO* w = WrapAsio(real, kFake, id, L"Fake");
	g_dev = w;
	w->init(nullptr);
	Create(w);
	w->start();
	g_write = Encode(ASIOSTFloat32LSB, 0.5);
	g_ready = 1;
	real->cb.bufferSwitch(0, ASIOTrue);
	Check(Error(ASIOSTFloat32LSB, real->bufs[4], 0.25) < 1e-6 && real->readyCalls == 1, L"outputReady inside the callback");
	g_ready = 2;
	real->cb.bufferSwitch(1, ASIOFalse);   // 콜백은 바로 끝나고
	std::vector<uint8_t> before = real->bufs[5];
	for (int k : {1, 2})
		memcpy(g_info[k].buffers[1], g_write.data(), g_write.size());
	w->outputReady();                      // 나중에 채워서 알림
	Check(before != real->bufs[5] && Error(ASIOSTFloat32LSB, real->bufs[5], 0.25) < 1e-6, L"outputReady after the callback");
	g_ready = 0;                           // 더 안 알려 주면 다시 콜백 끝에서
	for (int i = 0; i < 4; i++)
		real->cb.bufferSwitch(i & 1, ASIOTrue);
	std::fill(real->bufs[5].begin(), real->bufs[5].end(), static_cast<uint8_t>(0));
	real->cb.bufferSwitch(1, ASIOTrue);
	Check(Error(ASIOSTFloat32LSB, real->bufs[5], 0.25) < 1e-6, L"host that stops calling outputReady still gets processed");
	Config("If: sampleRate == 96000\nPreamp: -12.0411998 dB\nEndIf:\n");
	real->rate = 96000;
	real->cb.sampleRateDidChange(96000);
	bool ok = false;
	for (int i = 0; i < 400 && !ok; i++)
	{
		Sleep(5);
		real->cb.bufferSwitch(0, ASIOTrue);
		ok = Error(ASIOSTFloat32LSB, real->bufs[4], 0.125) < 1e-6;
	}
	Check(ok && g_rateSeen == 96000, L"sample rate change rebuilds the engine");
	w->setSampleRate(48000);
	for (int i = 0; i < 4; i++)
		real->cb.bufferSwitch(i & 1, ASIOTrue);
	Check(Error(ASIOSTFloat32LSB, real->bufs[4], 0.5) < 1e-6, L"setSampleRate rebuilds the engine");
	Check(w->createBuffers(g_info, 4, kN, &g_hostCb) == ASE_InvalidMode, L"createBuffers twice is refused");
	char nm[32];
	w->getDriverName(nm);
	Check(std::string(nm) == "DDALKKAK EQ: Fake" && w->getDriverVersion() == 7, L"driver name");
	w->Release();   // stop · dispose 없이 놓아도
	Check(g_alive == 0, L"release cleans up");

	// DSD: 버퍼를 안 바꿔치기
	real = new FakeDriver;
	real->type = ASIOSTDSDInt8MSB1;
	real->bytes = 1;
	w = WrapAsio(real, kFake, id, L"Fake");
	w->init(nullptr);
	Create(w);
	Check(g_info[1].buffers[0] == real->infos[1].buffers[0], L"DSD goes straight to the driver");
	w->Release();
}

// ---------- 등록 · COM ----------
struct FakeFactory final : public IClassFactory
{
	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		*ppv = iid == __uuidof(IUnknown) || iid == __uuidof(IClassFactory) ? this : nullptr;
		return *ppv ? S_OK : E_NOINTERFACE;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return 2; }
	STDMETHODIMP_(ULONG) Release() override { return 1; }
	STDMETHODIMP CreateInstance(IUnknown*, REFIID iid, void** ppv) override
	{
		auto* f = new FakeDriver;
		const HRESULT hr = f->QueryInterface(iid, ppv);
		f->Release();
		return hr;
	}
	STDMETHODIMP LockServer(BOOL) override { return S_OK; }
};

static void TestRegistry(const wchar_t* dll)
{
	wprintf(L"registry\n");
	const wchar_t* root = L"Software\\DDALKKAK_EQ_asio_test";
	RegDeleteTreeW(HKEY_CURRENT_USER, root);
	HKEY k;
	if (RegCreateKeyExW(HKEY_CURRENT_USER, root, 0, nullptr, 0, KEY_ALL_ACCESS, nullptr, &k, nullptr) != ERROR_SUCCESS)
		return Check(false, L"test key");
	HMODULE m = dll ? LoadLibraryW(dll) : nullptr;
	Check(!dll || m, L"DdkAsio.dll loads");
	wchar_t fake[64];
	StringFromGUID2(kFake, fake, 64);
	RegOverridePredefKey(HKEY_LOCAL_MACHINE, k);
	RegPutText(L"SOFTWARE\\ASIO\\Fake DAC", L"CLSID", fake);
	RegPutText(L"SOFTWARE\\ASIO\\Other (EQ APO XT)", L"CLSID", L"{70BAAE4F-75CA-4AAF-A53A-793B38C1E57E}");
	auto l = AsioDrivers();
	Check(l.size() == 1 && l[0].name == L"Fake DAC" && !l[0].attached, L"list");
	const bool reg = !l.empty() && AsioRegister(l[0], L"C:\\x\\DdkAsio.dll");
	l = AsioDrivers();
	Check(reg && l.size() == 1 && l[0].attached && l[0].present, L"attach: wrapper is marked, not listed as another driver");
	Check(RegText(HKEY_LOCAL_MACHINE, L"SOFTWARE\\ASIO\\Fake DAC (DDALKKAK EQ)", L"CLSID") == l[0].wrapper, L"host sees the new driver");
	if (m && l.size() == 1)
	{
		CLSID id;
		CLSIDFromString(l[0].wrapper.c_str(), &id);
		auto get = reinterpret_cast<HRESULT(STDAPICALLTYPE*)(REFCLSID, REFIID, void**)>(GetProcAddress(m, "DllGetClassObject"));
		auto unload = reinterpret_cast<HRESULT(STDAPICALLTYPE*)()>(GetProcAddress(m, "DllCanUnloadNow"));
		IClassFactory* f = nullptr;
		IASIO* a = nullptr;
		Check(get && SUCCEEDED(get(id, __uuidof(IClassFactory), reinterpret_cast<void**>(&f))), L"class object");
		Check(f && SUCCEEDED(f->CreateInstance(nullptr, id, reinterpret_cast<void**>(&a))) && a, L"instance by CLSID as interface id");
		static FakeFactory ff;
		DWORD cookie = 0;
		CoRegisterClassObject(kFake, &ff, CLSCTX_INPROC_SERVER, REGCLS_MULTIPLEUSE, &cookie);
		if (a)
		{
			ASIOInt32 i = 0, o = 0;
			Check(a->getChannels(&i, &o) == ASE_NotPresent, L"before init");
			Check(a->init(nullptr) == ASIOTrue && a->getChannels(&i, &o) == ASE_OK && o == 4, L"init opens the original driver");
			a->Release();
		}
		if (f)
			f->Release();
		CoRevokeClassObject(cookie);
		Check(unload && unload() == S_OK && g_alive == 0, L"can unload");
		Check(get(kFake, __uuidof(IClassFactory), reinterpret_cast<void**>(&f)) == CLASS_E_CLASSNOTAVAILABLE, L"unknown class");
	}
	RegDeleteTreeW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\ASIO\\Fake DAC");
	l = AsioDrivers();
	Check(l.size() == 1 && !l[0].present && l[0].name == L"Fake DAC", L"removed original still listed so it can be detached");
	if (!l.empty())
		AsioUnregister(l[0]);
	Check(AsioDrivers().empty() && SubKeys(L"SOFTWARE\\Classes\\CLSID").empty(), L"detach leaves nothing");
	RegOverridePredefKey(HKEY_LOCAL_MACHINE, nullptr);
	RegCloseKey(k);
	RegDeleteTreeW(HKEY_CURRENT_USER, root);
	if (m)
		FreeLibrary(m);
}

int wmain(int argc, wchar_t** argv)
{
	setvbuf(stdout, nullptr, _IONBF, 0);
	CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
	wchar_t t[MAX_PATH];
	GetTempPathW(MAX_PATH, t);
	const std::wstring dir = std::wstring(t) + L"ddk_asio_test_" + std::to_wstring(GetCurrentProcessId());
	CreateDirectoryW(dir.c_str(), nullptr);
	g_config = dir + L"\\config.txt";
	SetEnvironmentVariableW(L"DDK_CONFIG_PATH", g_config.c_str());
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", dir.c_str());
	TestWrapper();
	TestRegistry(argc > 1 ? argv[1] : nullptr);
	WIN32_FIND_DATAW fd;
	HANDLE h = FindFirstFileW((dir + L"\\*.txt").c_str(), &fd);
	if (h != INVALID_HANDLE_VALUE)
	{
		do
			DeleteFileW((dir + L"\\" + fd.cFileName).c_str());
		while (FindNextFileW(h, &fd));
		FindClose(h);
	}
	RemoveDirectoryW(dir.c_str());
	wprintf(L"%d passed, %d failed\n", g_pass, g_fail);
	CoUninitialize();
	return g_fail ? 1 : 0;
}
