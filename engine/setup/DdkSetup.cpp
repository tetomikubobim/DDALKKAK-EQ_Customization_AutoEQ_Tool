// 딸깍EQ 엔진 설치 도구. 앱이 부름 (list 외에는 관리자 권한 필요 — 앱이 UAC 로 실행).
//   DdkSetup list                         장치 목록 (관리자 권한 불필요)
//   DdkSetup install <엔진 dll>           엔진 설치·등록, 설정/상태 폴더 준비
//   DdkSetup attach <장치 id> [mode]      장치에 엔진 걸기 (mode: sfx-mfx 기본 | sfx-efx | lfx-gfx)
//   DdkSetup detach <장치 id>             원래대로 되돌리기
//   DdkSetup asio-attach <clsid>         ASIO 드라이버를 감싼 '이름 (DDALKKAK EQ)' 드라이버 등록 (원래 것은 그대로)
//   DdkSetup asio-detach <clsid>         그 등록 지우기 (원래 CLSID 나 감싼 것의 CLSID)
//   DdkSetup uninstall                    모든 장치 되돌리고 엔진 제거
//   DdkSetup restart-audio                Windows 오디오 서비스 다시 시작
// 출력: UTF-8 줄. "ok …" / "error …" / list 는 탭으로 나눈 "device\t…" 줄.
#include <windows.h>
#include <aclapi.h>
#include <mmdeviceapi.h>
#include <propsys.h>
#include <sddl.h>
#include <shellapi.h>

#include "../apo/AsioReg.h"
#include "../apo/Shared.h"

#include <cstdio>
#include <string>
#include <vector>

using namespace ddk;

static const wchar_t kRender[] = L"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\MMDevices\\Audio\\Render\\";
static const wchar_t kDefaultMode[] = L"{C18E2F7E-933D-4965-B7D1-1EEF228D2AF3}";
static const wchar_t kAudioKey[] = L"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Audio";
static const wchar_t kProtectedDG[] = L"DisableProtectedAudioDG";

// FX 자리 (PKEY_FX_*): 1 믹스 전(LFX) 2 믹스 후(GFX) 5 스트림(SFX) 6 모드(MFX) 7 엔드포인트(EFX)
static const wchar_t* kFx[] = {L"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},1", L"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},2",
	L"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5", L"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6",
	L"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},7"};
// 처리 모드 (SFX, MFX, EFX)
static const wchar_t* kModes[] = {L"{d3993a3f-99c2-4402-b5ec-a92a0367664b},5", L"{d3993a3f-99c2-4402-b5ec-a92a0367664b},6",
	L"{d3993a3f-99c2-4402-b5ec-a92a0367664b},7"};

static FILE* g_out = nullptr;   // --out <파일> (UAC 로 실행되면 앱이 콘솔 출력을 못 받음)

static void Out(const std::wstring& s)
{
	std::wstring line = s + L"\n";
	int n = WideCharToMultiByte(CP_UTF8, 0, line.c_str(), static_cast<int>(line.size()), nullptr, 0, nullptr, nullptr);
	std::string u(n, '\0');
	WideCharToMultiByte(CP_UTF8, 0, line.c_str(), static_cast<int>(line.size()), u.data(), n, nullptr, nullptr);
	FILE* f = g_out ? g_out : stdout;
	fwrite(u.data(), 1, u.size(), f);
	fflush(f);
}

static int Fail(const std::wstring& msg)
{
	Out(L"error\t" + msg);
	return 1;
}

static bool EnablePrivilege(const wchar_t* name)
{
	HANDLE tok;
	if (!OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, &tok))
		return false;
	TOKEN_PRIVILEGES tp = {};
	tp.PrivilegeCount = 1;
	tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED;
	bool ok = LookupPrivilegeValueW(nullptr, name, &tp.Privileges[0].Luid) &&
		AdjustTokenPrivileges(tok, FALSE, &tp, 0, nullptr, nullptr) && GetLastError() == ERROR_SUCCESS;
	CloseHandle(tok);
	return ok;
}

static bool IsAdmin()
{
	BOOL member = FALSE;
	PSID admins = nullptr;
	SID_IDENTIFIER_AUTHORITY nt = SECURITY_NT_AUTHORITY;
	if (AllocateAndInitializeSid(&nt, 2, SECURITY_BUILTIN_DOMAIN_RID, DOMAIN_ALIAS_RID_ADMINS, 0, 0, 0, 0, 0, 0, &admins))
	{
		CheckTokenMembership(nullptr, admins, &member);
		FreeSid(admins);
	}
	return member != FALSE;
}

// ---------- 레지스트리 값 (문자열 / 여러 줄) ----------
struct Saved
{
	DWORD type = 0;      // 0 = 값 없음
	std::wstring text;   // REG_MULTI_SZ 는 '|' 로 이음
};

static Saved ReadValue(HKEY k, const wchar_t* name)
{
	Saved s;
	DWORD type = 0, size = 0;
	if (RegQueryValueExW(k, name, nullptr, &type, nullptr, &size) != ERROR_SUCCESS)
		return s;
	std::vector<wchar_t> buf(size / sizeof(wchar_t) + 2, 0);
	if (RegQueryValueExW(k, name, nullptr, &type, reinterpret_cast<BYTE*>(buf.data()), &size) != ERROR_SUCCESS)
		return s;
	s.type = type;
	if (type == REG_MULTI_SZ)
	{
		for (const wchar_t* p = buf.data(); *p; p += wcslen(p) + 1)
			s.text += (s.text.empty() ? L"" : L"|") + std::wstring(p);
	}
	else if (type == REG_SZ || type == REG_EXPAND_SZ)
		s.text = buf.data();
	else
		s.type = 0;   // 이 도구가 다루지 않는 종류는 건드리지 않음
	return s;
}

static LSTATUS WriteValue(HKEY k, const wchar_t* name, const Saved& s)
{
	if (s.type == 0)
	{
		LSTATUS r = RegDeleteValueW(k, name);
		return r == ERROR_FILE_NOT_FOUND ? ERROR_SUCCESS : r;
	}
	if (s.type == REG_MULTI_SZ)
	{
		std::wstring m;
		size_t start = 0;
		while (true)
		{
			size_t bar = s.text.find(L'|', start);
			m += s.text.substr(start, bar == std::wstring::npos ? std::wstring::npos : bar - start);
			m += L'\0';
			if (bar == std::wstring::npos)
				break;
			start = bar + 1;
		}
		m += L'\0';
		return RegSetValueExW(k, name, 0, REG_MULTI_SZ, reinterpret_cast<const BYTE*>(m.data()),
			static_cast<DWORD>(m.size() * sizeof(wchar_t)));
	}
	return RegSetValueExW(k, name, 0, s.type, reinterpret_cast<const BYTE*>(s.text.c_str()),
		static_cast<DWORD>((s.text.size() + 1) * sizeof(wchar_t)));
}

static std::wstring SafeId(const std::wstring& id)
{
	std::wstring r;
	for (wchar_t c : id)
		if (iswalnum(c) || c == L'-')
			r += c;
	return r;
}

static std::wstring BackupPath(const std::wstring& id)
{
	return ProgramDataDir() + L"\\backup\\" + SafeId(id) + L".txt";
}

// ---------- 폴더 권한 ----------
static bool MakeDir(const std::wstring& path, const wchar_t* sddl)
{
	CreateDirectoryW(path.c_str(), nullptr);
	PSECURITY_DESCRIPTOR sd = nullptr;
	if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, &sd, nullptr))
		return false;
	BOOL present = FALSE, defaulted = FALSE;
	PACL dacl = nullptr;
	GetSecurityDescriptorDacl(sd, &present, &dacl, &defaulted);
	DWORD r = SetNamedSecurityInfoW(const_cast<wchar_t*>(path.c_str()), SE_FILE_OBJECT,
		DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION, nullptr, nullptr, dacl, nullptr);
	LocalFree(sd);
	return r == ERROR_SUCCESS;
}

// SY·관리자 모두, 사용자 읽기, LOCAL SERVICE(오디오 서비스) 읽기
static const wchar_t kSddlRoot[] = L"D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FRFX;;;BU)(A;OICI;FRFX;;;LS)";
// 설정: 사용자가 고칠 수 있음 (앱이 관리자 권한 없이 씀), 오디오 서비스는 읽기
static const wchar_t kSddlConfig[] = L"D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1301bf;;;BU)(A;OICI;FRFX;;;LS)";
// 상태: 오디오 서비스와 재생 프로그램(ASIO, 사용자 권한)이 씀
static const wchar_t kSddlStatus[] = L"D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1301bf;;;BU)(A;OICI;0x1301bf;;;LS)";
// 백업: 관리자만
static const wchar_t kSddlBackup[] = L"D:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FRFX;;;BU)";

// ---------- 오디오 서비스 ----------
static bool WaitState(SC_HANDLE svc, DWORD state)
{
	SERVICE_STATUS st;
	for (int i = 0; i < 150; i++)
	{
		if (QueryServiceStatus(svc, &st) && st.dwCurrentState == state)
			return true;
		Sleep(100);
	}
	return false;
}

static bool RestartAudio()
{
	SC_HANDLE scm = OpenSCManagerW(nullptr, nullptr, SC_MANAGER_CONNECT);
	if (!scm)
		return false;
	SC_HANDLE svc = OpenServiceW(scm, L"Audiosrv", SERVICE_STOP | SERVICE_START | SERVICE_QUERY_STATUS | SERVICE_ENUMERATE_DEPENDENTS);
	bool ok = false;
	if (svc)
	{
		std::vector<std::wstring> deps;
		DWORD need = 0, count = 0;
		EnumDependentServicesW(svc, SERVICE_ACTIVE, nullptr, 0, &need, &count);
		if (need)
		{
			std::vector<BYTE> buf(need);
			auto* list = reinterpret_cast<ENUM_SERVICE_STATUSW*>(buf.data());
			if (EnumDependentServicesW(svc, SERVICE_ACTIVE, list, need, &need, &count))
				for (DWORD i = 0; i < count; i++)
					deps.push_back(list[i].lpServiceName);
		}
		SERVICE_STATUS st;
		for (auto& name : deps)
			if (SC_HANDLE d = OpenServiceW(scm, name.c_str(), SERVICE_STOP | SERVICE_QUERY_STATUS))
			{
				ControlService(d, SERVICE_CONTROL_STOP, &st);
				WaitState(d, SERVICE_STOPPED);
				CloseServiceHandle(d);
			}
		ControlService(svc, SERVICE_CONTROL_STOP, &st);
		WaitState(svc, SERVICE_STOPPED);
		ok = StartServiceW(svc, 0, nullptr) != FALSE && WaitState(svc, SERVICE_RUNNING);
		for (auto& name : deps)
			if (SC_HANDLE d = OpenServiceW(scm, name.c_str(), SERVICE_START))
			{
				StartServiceW(d, 0, nullptr);
				CloseServiceHandle(d);
			}
		CloseServiceHandle(svc);
	}
	CloseServiceHandle(scm);
	return ok;
}

// ---------- 장치 목록 ----------
static std::wstring Prop(IPropertyStore* s, const PROPERTYKEY& k)
{
	PROPVARIANT v;
	PropVariantInit(&v);
	std::wstring r;
	if (SUCCEEDED(s->GetValue(k, &v)) && v.vt == VT_LPWSTR && v.pwszVal)
		r = v.pwszVal;
	PropVariantClear(&v);
	return r;
}

static const wchar_t* kEqApo[] = {L"{EACD2258-FCAC-4FF4-B36D-419E924A6D79}", L"{EC1CC9CE-FAED-4822-828A-82A81A6F018F}"};

// Equalizer APO 가 아직 깔려 있는지 (지워도 장치에 적힌 값 · HKLM\\SOFTWARE\\EqualizerAPO 는 남을 수 있어서 등록과 파일로 봄)
static bool EqApoAlive()
{
	for (auto* c : kEqApo)
	{
		wchar_t buf[1024];
		DWORD size = sizeof(buf);
		if (RegGetValueW(HKEY_LOCAL_MACHINE, (std::wstring(L"SOFTWARE\\Classes\\CLSID\\") + c + L"\\InprocServer32").c_str(), nullptr,
				RRF_RT_REG_SZ, nullptr, buf, &size) != ERROR_SUCCESS)
			continue;
		std::wstring file = buf;
		if (file.size() >= 2 && file.front() == L'"')
			file = file.substr(1, file.find(L'"', 1) - 1);
		if (!file.empty() && GetFileAttributesW(file.c_str()) != INVALID_FILE_ATTRIBUTES)
			return true;
	}
	return false;
}

static bool IsEqApo(const std::wstring& clsid)
{
	return _wcsicmp(clsid.c_str(), kEqApo[0]) == 0 || _wcsicmp(clsid.c_str(), kEqApo[1]) == 0;
}

static std::wstring Owner(const std::wstring& clsid)
{
	if (clsid.empty())
		return L"";
	if (_wcsicmp(clsid.c_str(), kPreMixClsidText) == 0 || _wcsicmp(clsid.c_str(), kPostMixClsidText) == 0)
		return L"ddalkkak";
	if (IsEqApo(clsid))
		return EqApoAlive() ? L"equalizerapo" : L"";   // 지워진 것은 없는 것과 같음
	return L"other";
}

static bool OursIn(HKEY k)
{
	for (auto* n : kFx)
		if (Owner(ReadValue(k, n).text) == L"ddalkkak")
			return true;
	return false;
}

static int List()
{
	CoInitializeEx(nullptr, COINIT_MULTITHREADED);
	IMMDeviceEnumerator* en = nullptr;
	if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator),
			reinterpret_cast<void**>(&en))))
		return Fail(L"cannot enumerate devices");
	static const PROPERTYKEY kName = {{0x026e516e, 0xb814, 0x414b, {0x83, 0xcd, 0x85, 0x6d, 0x6f, 0xef, 0x48, 0x22}}, 2};
	static const PROPERTYKEY kDesc = {{0xa45c254e, 0xdf1c, 0x4efd, {0x80, 0x20, 0x67, 0xd1, 0x46, 0xa8, 0x50, 0xe0}}, 2};
	IMMDevice* def = nullptr;
	std::wstring defId;
	if (SUCCEEDED(en->GetDefaultAudioEndpoint(eRender, eMultimedia, &def)))
	{
		LPWSTR id = nullptr;
		def->GetId(&id);
		defId = id ? id : L"";
		CoTaskMemFree(id);
		def->Release();
	}
	IMMDeviceCollection* col = nullptr;
	en->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &col);
	UINT n = 0;
	if (col)
		col->GetCount(&n);
	Out(L"#\tid\tdevice\tconnection\tdefault\tLFX\tGFX\tSFX\tMFX\tEFX\tattached\tbackup");
	for (UINT i = 0; i < n; i++)
	{
		IMMDevice* d = nullptr;
		if (FAILED(col->Item(i, &d)))
			continue;
		LPWSTR idp = nullptr;
		d->GetId(&idp);
		std::wstring full = idp ? idp : L"";
		CoTaskMemFree(idp);
		std::wstring id = full.substr(full.find(L'}') + 2);   // "{0.0.0.00000000}.{guid}" → "{guid}"
		IPropertyStore* ps = nullptr;
		std::wstring name, desc;
		if (SUCCEEDED(d->OpenPropertyStore(STGM_READ, &ps)))
		{
			name = Prop(ps, kName);
			desc = Prop(ps, kDesc);
			ps->Release();
		}
		d->Release();
		std::wstring line = L"device\t" + id + L"\t" + name + L"\t" + desc + L"\t" + (full == defId ? L"1" : L"0");
		HKEY k;
		bool ours = false;
		if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, (std::wstring(kRender) + id + L"\\FxProperties").c_str(), 0, KEY_READ, &k) ==
			ERROR_SUCCESS)
		{
			for (auto* fx : kFx)
			{
				Saved s = ReadValue(k, fx);
				std::wstring o = Owner(s.text);
				ours = ours || o == L"ddalkkak";
				line += L"\t" + o;
			}
			RegCloseKey(k);
		}
		else
			line += L"\t\t\t\t\t";
		line += std::wstring(L"\t") + (ours ? L"1" : L"0");
		line += std::wstring(L"\t") + (GetFileAttributesW(BackupPath(id).c_str()) != INVALID_FILE_ATTRIBUTES ? L"1" : L"0");
		Out(line);
	}
	if (col)
		col->Release();
	en->Release();
	for (auto& a : AsioDrivers())
		Out(L"asio\t" + a.wrapper + L"\t" + a.name + L"\t" + a.clsid + L"\t" + (a.attached ? L"1" : L"0") + L"\t" +
			(a.present ? L"1" : L"0"));
	HKEY ak;
	DWORD dg = 0, size = sizeof(dg);
	bool installed = RegOpenKeyExW(HKEY_LOCAL_MACHINE, kRegKey, 0, KEY_READ, &ak) == ERROR_SUCCESS;
	std::wstring installPath;
	if (installed)
	{
		wchar_t buf[MAX_PATH];
		DWORD bs = sizeof(buf);
		if (RegQueryValueExW(ak, kRegInstallPath, nullptr, nullptr, reinterpret_cast<BYTE*>(buf), &bs) == ERROR_SUCCESS)
			installPath = buf;
		RegCloseKey(ak);
	}
	RegGetValueW(HKEY_LOCAL_MACHINE, kAudioKey, kProtectedDG, RRF_RT_REG_DWORD, nullptr, &dg, &size);
	Out(L"engine\t" + std::wstring(installed ? L"installed" : L"absent") + L"\t" + installPath + L"\t" + ConfigPath() +
		L"\tprotectedAudioDG=" + std::to_wstring(dg));
	return 0;
}

// ---------- ASIO ----------
static std::wstring OwnDir()
{
	wchar_t p[MAX_PATH];
	GetModuleFileNameW(nullptr, p, MAX_PATH);
	std::wstring s = p;
	return s.substr(0, s.find_last_of(L'\\'));
}

// DdkAsio.dll 을 설치 폴더로 (재생 프로그램이 쓰고 있으면 새 이름으로). 빈 문자열 = 실패
static std::wstring CopyAsioDll()
{
	const std::wstring src = OwnDir() + L"\\DdkAsio.dll", dir = RegText(HKEY_LOCAL_MACHINE, kRegKey, kRegInstallPath);
	if (dir.empty() || GetFileAttributesW(src.c_str()) == INVALID_FILE_ATTRIBUTES)
		return L"";
	std::wstring dst = dir + L"\\DdkAsio.dll";
	if (!CopyFileW(src.c_str(), dst.c_str(), FALSE))
	{
		SYSTEMTIME t;
		GetLocalTime(&t);
		wchar_t name[64];
		swprintf_s(name, L"\\DdkAsio_%04u%02u%02u%02u%02u%02u.dll", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
		dst = dir + name;
		if (!CopyFileW(src.c_str(), dst.c_str(), FALSE))
			return L"";
	}
	RegPutText(kRegKey, L"AsioDll", dst);
	return dst;
}

static int AsioAttach(const std::wstring& clsid)
{
	for (auto& d : AsioDrivers())
	{
		if (_wcsicmp(d.clsid.c_str(), clsid.c_str()) != 0 && _wcsicmp(d.wrapper.c_str(), clsid.c_str()) != 0)
			continue;
		MakeDir(ProgramDataDir() + L"\\status", kSddlStatus);   // 재생 프로그램(사용자 권한)이 상태를 남길 수 있게
		const std::wstring dll = CopyAsioDll();
		if (dll.empty())
			return Fail(L"cannot copy DdkAsio.dll (install the engine first)");
		if (!AsioRegister(d, dll))
		{
			AsioUnregister(d);
			return Fail(L"cannot register the ASIO driver");
		}
		Out(L"ok\tasio attached\t" + d.wrapper + L"\t" + d.name);
		return 0;
	}
	return Fail(L"unknown ASIO driver " + clsid);
}

static int AsioDetach(const std::wstring& clsid)
{
	for (auto& d : AsioDrivers())
		if (d.attached && (_wcsicmp(d.clsid.c_str(), clsid.c_str()) == 0 || _wcsicmp(d.wrapper.c_str(), clsid.c_str()) == 0))
		{
			AsioUnregister(d);
			Out(L"ok\tasio detached\t" + d.wrapper);
			return 0;
		}
	return Fail(L"ASIO driver is not attached " + clsid);
}

// 엔진 업데이트 때: 이미 감싼 드라이버가 있으면 DLL 도 새로
static void RefreshAsio()
{
	std::wstring dll;
	for (auto& d : AsioDrivers())
	{
		if (!d.attached)
			continue;
		if (dll.empty() && (dll = CopyAsioDll()).empty())
		{
			Out(L"warning\tcannot update DdkAsio.dll");
			return;
		}
		AsioRegister(d, dll);
	}
}

// ---------- 설치 ----------
static int Install(const std::wstring& srcDll)
{
	if (GetFileAttributesW(srcDll.c_str()) == INVALID_FILE_ATTRIBUTES)
		return Fail(L"engine DLL not found: " + srcDll);
	wchar_t pf[MAX_PATH];
	GetEnvironmentVariableW(L"ProgramFiles", pf, MAX_PATH);
	std::wstring dir = std::wstring(pf) + L"\\DDALKKAK_EQ";
	CreateDirectoryW(dir.c_str(), nullptr);
	dir += L"\\engine";
	CreateDirectoryW(dir.c_str(), nullptr);
	// 오디오 서비스가 쓰고 있는 이전 DLL 은 덮어쓸 수 없음 → 이름에 시각을 붙여 새로 두고 등록을 옮김
	std::wstring dll = dir + L"\\DdalkkakEngine.dll";
	if (!CopyFileW(srcDll.c_str(), dll.c_str(), FALSE))
	{
		SYSTEMTIME t;
		GetLocalTime(&t);
		wchar_t name[64];
		swprintf_s(name, L"\\DdalkkakEngine_%04u%02u%02u%02u%02u%02u.dll", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
		dll = dir + name;
		if (!CopyFileW(srcDll.c_str(), dll.c_str(), FALSE))
			return Fail(L"cannot copy engine DLL (" + std::to_wstring(GetLastError()) + L")");
	}
	HMODULE m = LoadLibraryW(dll.c_str());
	if (!m)
		return Fail(L"cannot load engine DLL (" + std::to_wstring(GetLastError()) + L")");
	auto reg = reinterpret_cast<HRESULT(STDAPICALLTYPE*)()>(GetProcAddress(m, "DllRegisterServer"));
	HRESULT hr = reg ? reg() : E_FAIL;
	FreeLibrary(m);
	if (FAILED(hr))
		return Fail(L"DllRegisterServer failed");

	std::wstring data = ProgramDataDir();
	bool okDirs = MakeDir(data, kSddlRoot) && MakeDir(data + L"\\config", kSddlConfig) &&
		MakeDir(data + L"\\status", kSddlStatus) && MakeDir(data + L"\\backup", kSddlBackup);
	if (!okDirs)
		return Fail(L"cannot prepare data folders");
	std::wstring config = data + L"\\config\\config.txt";
	if (GetFileAttributesW(config.c_str()) == INVALID_FILE_ATTRIBUTES)
	{
		FILE* f = nullptr;
		if (_wfopen_s(&f, config.c_str(), L"wb") == 0 && f)
		{
			fputs("# DDALKKAK EQ engine configuration (EqualizerAPO syntax)\n", f);
			fclose(f);
		}
	}

	HKEY k;
	if (RegCreateKeyExW(HKEY_LOCAL_MACHINE, kRegKey, 0, nullptr, 0, KEY_ALL_ACCESS, nullptr, &k, nullptr) != ERROR_SUCCESS)
		return Fail(L"cannot write registry");
	WriteValue(k, kRegInstallPath, {REG_SZ, dir});
	WriteValue(k, kRegConfigPath, {REG_SZ, config});
	WriteValue(k, L"EngineDll", {REG_SZ, dll});
	// 서명 안 된 APO 를 오디오 서비스가 불러오게 (원래 값은 기억해 두고 제거 때 되돌림)
	HKEY ak;
	if (RegCreateKeyExW(HKEY_LOCAL_MACHINE, kAudioKey, 0, nullptr, 0, KEY_READ | KEY_WRITE, nullptr, &ak, nullptr) == ERROR_SUCCESS)
	{
		DWORD old = 0, size = sizeof(old), type = 0;
		bool had = RegQueryValueExW(ak, kProtectedDG, nullptr, &type, reinterpret_cast<BYTE*>(&old), &size) == ERROR_SUCCESS;
		DWORD prevNoted = 0, ps = sizeof(prevNoted);
		if (RegQueryValueExW(k, L"PrevProtectedAudioDG", nullptr, nullptr, reinterpret_cast<BYTE*>(&prevNoted), &ps) != ERROR_SUCCESS)
		{
			DWORD note = had ? old : 0xFFFFFFFF;   // 0xFFFFFFFF = 원래 값 없음
			RegSetValueExW(k, L"PrevProtectedAudioDG", 0, REG_DWORD, reinterpret_cast<const BYTE*>(&note), sizeof(note));
		}
		DWORD one = 1;
		RegSetValueExW(ak, kProtectedDG, 0, REG_DWORD, reinterpret_cast<const BYTE*>(&one), sizeof(one));
		RegCloseKey(ak);
	}
	RegCloseKey(k);
	RefreshAsio();
	Out(L"ok\tinstalled\t" + dll);
	return 0;
}

static HKEY OpenFx(const std::wstring& id, DWORD* disp)
{
	if (!EnablePrivilege(SE_RESTORE_NAME) || !EnablePrivilege(SE_BACKUP_NAME))
		return nullptr;
	HKEY k = nullptr;
	std::wstring path = std::wstring(kRender) + id + L"\\FxProperties";
	if (RegCreateKeyExW(HKEY_LOCAL_MACHINE, path.c_str(), 0, nullptr, REG_OPTION_BACKUP_RESTORE, KEY_READ | KEY_WRITE,
			nullptr, &k, disp) != ERROR_SUCCESS)
		return nullptr;
	return k;
}

static bool ValidId(const std::wstring& id)
{
	HKEY k;
	if (id.size() < 38 || id[0] != L'{')
		return false;
	if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, (std::wstring(kRender) + id).c_str(), 0, KEY_READ, &k) != ERROR_SUCCESS)
		return false;
	RegCloseKey(k);
	return true;
}

static int Attach(const std::wstring& id, const std::wstring& mode, bool restart)
{
	if (!ValidId(id))
		return Fail(L"unknown playback device " + id);
	DWORD disp = 0;
	HKEY k = OpenFx(id, &disp);
	if (!k)
		return Fail(L"cannot open device effects (run as administrator)");
	std::wstring bp = BackupPath(id);
	// 걸기 전 상태를 기억. 우리 것이 하나도 없으면 (처음이거나, 드라이버 재설치 · 다른 프로그램이 가져간 뒤) 지금 상태가 원래 상태
	if (GetFileAttributesW(bp.c_str()) == INVALID_FILE_ATTRIBUTES || !OursIn(k))
	{
		std::wstring text = L"created_key=" + std::wstring(disp == REG_CREATED_NEW_KEY ? L"1" : L"0") + L"\n";
		for (auto* n : kFx)
		{
			Saved s = ReadValue(k, n);
			text += std::wstring(n) + L"\t" + std::to_wstring(s.type) + L"\t" + s.text + L"\n";
		}
		for (auto* n : kModes)
		{
			Saved s = ReadValue(k, n);
			text += std::wstring(n) + L"\t" + std::to_wstring(s.type) + L"\t" + s.text + L"\n";
		}
		FILE* f = nullptr;
		if (_wfopen_s(&f, bp.c_str(), L"w, ccs=UTF-8") != 0 || !f)
		{
			RegCloseKey(k);
			return Fail(L"cannot write backup (install first)");
		}
		fputws(text.c_str(), f);
		fclose(f);
	}
	// 다른 APO 가 걸려 있었으면 알림 (원래 APO 이어 쓰기는 아직 없음 — 장치 효과가 꺼짐)
	for (auto* n : kFx)
	{
		std::wstring o = Owner(ReadValue(k, n).text);
		if (o == L"other" || o == L"equalizerapo")
			Out(L"warning\treplaces\t" + std::wstring(n) + L"\t" + o);
	}
	Saved pre{REG_SZ, kPreMixClsidText}, post{REG_SZ, kPostMixClsidText}, none{0, L""}, modes{REG_MULTI_SZ, kDefaultMode};
	LSTATUS r = ERROR_SUCCESS;
	auto set = [&](const wchar_t* n, const Saved& s) {
		if (r == ERROR_SUCCESS)
			r = WriteValue(k, n, s);
	};
	if (mode == L"lfx-gfx")
	{
		set(kFx[0], pre), set(kFx[1], post), set(kFx[2], none), set(kFx[3], none), set(kFx[4], none);
	}
	else if (mode == L"sfx-efx")
	{
		set(kFx[0], none), set(kFx[1], none), set(kFx[2], pre), set(kFx[3], none), set(kFx[4], post);
		set(kModes[0], modes), set(kModes[2], modes);
	}
	else
	{
		set(kFx[0], none), set(kFx[1], none), set(kFx[2], pre), set(kFx[3], post), set(kFx[4], none);
		set(kModes[0], modes), set(kModes[1], modes);
	}
	RegCloseKey(k);
	if (r != ERROR_SUCCESS)
		return Fail(L"cannot write device effects (" + std::to_wstring(r) + L")");
	Out(L"ok\tattached\t" + id + L"\t" + mode);
	if (restart)
		Out(RestartAudio() ? L"ok\taudio restarted" : L"warning\taudio restart failed");
	return 0;
}

static int Detach(const std::wstring& id, bool restart)
{
	std::wstring bp = BackupPath(id);
	FILE* f = nullptr;
	if (_wfopen_s(&f, bp.c_str(), L"r, ccs=UTF-8") != 0 || !f)
		return Fail(L"no backup for " + id + L" (not attached by this tool)");
	DWORD disp = 0;
	HKEY k = OpenFx(id, &disp);
	if (!k)
	{
		fclose(f);
		return Fail(L"cannot open device effects (run as administrator)");
	}
	if (!OursIn(k))   // 그 사이 다른 프로그램(Equalizer APO 등)이 가져갔거나 드라이버가 새로 깔림 → 지금 상태를 건드리지 않음
	{
		fclose(f);
		RegCloseKey(k);
		DeleteFileW(bp.c_str());
		Out(L"ok\tdetached\t" + id);
		return 0;
	}
	int created = 0;
	wchar_t line[4096];
	bool good = true;
	const bool eqAlive = EqApoAlive();
	std::wstring dead;   // 지워진 Equalizer APO 가 있던 자리의 끝 번호들
	while (fgetws(line, 4096, f))
	{
		std::wstring s(line);
		while (!s.empty() && (s.back() == L'\n' || s.back() == L'\r'))
			s.pop_back();
		if (s.rfind(L"created_key=", 0) == 0)
		{
			created = _wtoi(s.c_str() + 12);
			continue;
		}
		size_t t1 = s.find(L'\t'), t2 = s.find(L'\t', t1 + 1);
		if (t1 == std::wstring::npos || t2 == std::wstring::npos)
			continue;
		Saved v{static_cast<DWORD>(_wtoi(s.substr(t1 + 1, t2 - t1 - 1).c_str())), s.substr(t2 + 1)};
		const std::wstring name = s.substr(0, t1);
		const bool isMode = name.rfind(L"{d3993a3f", 0) == 0;   // 처리 모드 줄은 FX 줄들 뒤에 있음
		if (!eqAlive && IsEqApo(v.text))
		{
			v = Saved();   // 없는 프로그램을 다시 걸지 않고 비워 둠
			dead += name.back();
		}
		else if (isMode && dead.find(name.back()) != std::wstring::npos)
			v = Saved();
		good = WriteValue(k, name.c_str(), v) == ERROR_SUCCESS && good;
	}
	fclose(f);
	DWORD nSub = 0, nVal = 0;
	RegQueryInfoKeyW(k, nullptr, nullptr, nullptr, &nSub, nullptr, nullptr, &nVal, nullptr, nullptr, nullptr, nullptr);
	RegCloseKey(k);
	if (created && nSub == 0 && nVal == 0)   // 우리가 만든 빈 키만 지움 (OS 가 하위 키를 넣었으면 둠)
		RegDeleteKeyExW(HKEY_LOCAL_MACHINE, (std::wstring(kRender) + id + L"\\FxProperties").c_str(), KEY_WOW64_64KEY, 0);
	if (!good)
		return Fail(L"some values could not be restored; backup kept: " + bp);
	DeleteFileW(bp.c_str());
	Out(L"ok\tdetached\t" + id);
	if (restart)
		Out(RestartAudio() ? L"ok\taudio restarted" : L"warning\taudio restart failed");
	return 0;
}

static int Uninstall()
{
	// 걸어 둔 모든 장치 되돌리기
	std::wstring pattern = ProgramDataDir() + L"\\backup\\*.txt";
	WIN32_FIND_DATAW fd;
	HANDLE h = FindFirstFileW(pattern.c_str(), &fd);
	int failures = 0;
	if (h != INVALID_HANDLE_VALUE)
	{
		do
		{
			std::wstring name = fd.cFileName;
			std::wstring id = L"{" + name.substr(0, name.size() - 4) + L"}";
			failures += Detach(id, false);
		} while (FindNextFileW(h, &fd));
		FindClose(h);
	}
	Out(RestartAudio() ? L"ok\taudio restarted" : L"warning\taudio restart failed");
	for (auto& d : AsioDrivers())
		if (d.attached)
			AsioUnregister(d);
	HKEY k;
	std::wstring dll, installDir;
	if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, kRegKey, 0, KEY_READ, &k) == ERROR_SUCCESS)
	{
		dll = ReadValue(k, L"EngineDll").text;
		installDir = ReadValue(k, kRegInstallPath).text;
		DWORD prev = 0, size = sizeof(prev);
		if (RegQueryValueExW(k, L"PrevProtectedAudioDG", nullptr, nullptr, reinterpret_cast<BYTE*>(&prev), &size) == ERROR_SUCCESS)
		{
			// 다른 프로그램(EqualizerAPO 등)이 아직 쓰면 그대로 둠
			const bool otherApo = EqApoAlive();
			HKEY ak;
			if (!otherApo && RegOpenKeyExW(HKEY_LOCAL_MACHINE, kAudioKey, 0, KEY_WRITE, &ak) == ERROR_SUCCESS)
			{
				if (prev == 0xFFFFFFFF)
					RegDeleteValueW(ak, kProtectedDG);
				else
					RegSetValueExW(ak, kProtectedDG, 0, REG_DWORD, reinterpret_cast<const BYTE*>(&prev), sizeof(prev));
				RegCloseKey(ak);
			}
		}
		RegCloseKey(k);
	}
	if (!dll.empty())
	{
		if (HMODULE m = LoadLibraryW(dll.c_str()))
		{
			if (auto un = reinterpret_cast<HRESULT(STDAPICALLTYPE*)()>(GetProcAddress(m, "DllUnregisterServer")))
				un();
			FreeLibrary(m);
		}
	}
	if (!installDir.empty())
	{
		WIN32_FIND_DATAW f2;
		HANDLE h2 = FindFirstFileW((installDir + L"\\*.dll").c_str(), &f2);
		if (h2 != INVALID_HANDLE_VALUE)
		{
			do
			{
				std::wstring p = installDir + L"\\" + f2.cFileName;
				if (!DeleteFileW(p.c_str()))
					MoveFileExW(p.c_str(), nullptr, MOVEFILE_DELAY_UNTIL_REBOOT);
			} while (FindNextFileW(h2, &f2));
			FindClose(h2);
		}
		RemoveDirectoryW(installDir.c_str());
		RemoveDirectoryW(installDir.substr(0, installDir.find_last_of(L'\\')).c_str());
	}
	RegDeleteTreeW(HKEY_LOCAL_MACHINE, kRegKey);
	Out(failures ? L"warning\tuninstalled with restore failures" : L"ok\tuninstalled");
	return failures ? 1 : 0;
}

// 명령 여러 개를 ";" 로 이어 한 번에 (UAC 한 번): install <dll> ; attach <id> ; attach <id> sfx-efx
// 장치를 바꾼 명령이 있으면 끝에 오디오 서비스를 한 번만 다시 시작
int wmain(int argc, wchar_t** argv)
{
	std::vector<std::wstring> args(argv + 1, argv + argc);
	if (args.size() >= 2 && args[0] == L"--out")
	{
		_wfopen_s(&g_out, args[1].c_str(), L"wb");
		args.erase(args.begin(), args.begin() + 2);
	}
	auto finish = [](int code) {
		Out(L"exit\t" + std::to_wstring(code));
		if (g_out)
			fclose(g_out);
		return code;
	};
	if (args.empty())
	{
		Out(L"usage: DdkSetup [--out file] list | install <dll> | attach <id> [sfx-mfx|sfx-efx|lfx-gfx] | detach <id> | asio-attach <clsid> | asio-detach <clsid> | "
			L"uninstall | restart-audio   (join several with ;)");
		return finish(2);
	}
	if (args[0] == L"list")
		return finish(List());
	if (!IsAdmin())
		return finish(Fail(L"administrator rights required"));
	std::vector<std::vector<std::wstring>> cmds(1);
	for (auto& a : args)
	{
		if (a == L";")
			cmds.emplace_back();
		else
			cmds.back().push_back(a);
	}
	int code = 0;
	bool devicesChanged = false;
	for (auto& c : cmds)
	{
		if (c.empty())
			continue;
		const std::wstring& cmd = c[0];
		int r;
		if (cmd == L"install" && c.size() >= 2)
			r = Install(c[1]);
		else if (cmd == L"attach" && c.size() >= 2)
			r = Attach(c[1], c.size() >= 3 ? c[2] : L"sfx-mfx", false), devicesChanged = true;
		else if (cmd == L"detach" && c.size() >= 2)
			r = Detach(c[1], false), devicesChanged = true;
		else if (cmd == L"asio-attach" && c.size() >= 2)
			r = AsioAttach(c[1]);
		else if (cmd == L"asio-detach" && c.size() >= 2)
			r = AsioDetach(c[1]);
		else if (cmd == L"uninstall")
			r = Uninstall();
		else if (cmd == L"restart-audio")
			r = 0, devicesChanged = true;
		else
			r = Fail(L"unknown command " + cmd);
		if (r != 0)
		{
			code = r;
			break;   // 앞 명령이 실패하면 멈춤 (설치 실패 후 연결하지 않게)
		}
	}
	if (devicesChanged)
		Out(RestartAudio() ? L"ok\taudio restarted" : L"warning\taudio restart failed");
	return finish(code);
}
