// 0단계 확인용 APO 를 장치 하나에 걸고 / 떼는 도구 (관리자 권한 필요).
//   SpikeInstall install   <endpoint-id> <dll 경로>
//   SpikeInstall uninstall <endpoint-id>
// - DLL 을 C:\Program Files\DDALKKAK_EQ\spike 에 복사해 등록 (audiodg 가 읽을 수 있는 곳)
// - 장치의 FxProperties 는 ACL 을 바꾸지 않고 백업·복원 권한(SeRestorePrivilege)으로 씀
// - 건드리는 값의 원래 상태를 C:\ProgramData\DDALKKAK_EQ\spike_backup_<id>.txt 에 남기고, uninstall 때 그대로 되돌림
// - 끝나면 Windows 오디오 서비스를 다시 시작 (모든 장치 소리가 몇 초 끊김)
#include <windows.h>
#include <shlobj.h>

#include <cstdio>
#include <string>
#include <vector>

static const wchar_t kRender[] = L"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\MMDevices\\Audio\\Render\\";
static const wchar_t kInstallDir[] = L"C:\\Program Files\\DDALKKAK_EQ\\spike";
static const wchar_t kDataDir[] = L"C:\\ProgramData\\DDALKKAK_EQ";
static const wchar_t kPre[] = L"{7EE3EE74-4216-40C4-85B1-032B396E5580}";
static const wchar_t kPost[] = L"{720AC5BB-21D6-4E6D-BE02-EFEBBF64B9F6}";
static const wchar_t kDefaultMode[] = L"{C18E2F7E-933D-4965-B7D1-1EEF228D2AF3}";

// PKEY_FX_StreamEffectClsid / ModeEffectClsid, PKEY_SFX/MFX_ProcessingModes_Supported_For_Streaming
static const wchar_t* kNames[] = {
	L"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5",
	L"{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6",
	L"{d3993a3f-99c2-4402-b5ec-a92a0367664b},5",
	L"{d3993a3f-99c2-4402-b5ec-a92a0367664b},6",
};

static void Log(const wchar_t* fmt, ...)
{
	va_list a;
	va_start(a, fmt);
	vfwprintf(stdout, fmt, a);
	va_end(a);
	fputws(L"\n", stdout);
	fflush(stdout);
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

static std::wstring BackupPath(const std::wstring& id)
{
	std::wstring safe;
	for (wchar_t c : id)
		if (iswalnum(c) || c == L'-')
			safe += c;
	return std::wstring(kDataDir) + L"\\spike_backup_" + safe + L".txt";
}

// 값 하나: 종류(0 없음, REG_SZ, REG_MULTI_SZ) + 문자열 (MULTI 는 '|' 로 이음)
struct Saved
{
	DWORD type = 0;
	std::wstring text;
};

static Saved ReadValue(HKEY k, const wchar_t* name)
{
	Saved s;
	DWORD type = 0, size = 0;
	if (RegQueryValueExW(k, name, nullptr, &type, nullptr, &size) != ERROR_SUCCESS)
		return s;
	std::vector<wchar_t> buf(size / sizeof(wchar_t) + 2, 0);
	RegQueryValueExW(k, name, nullptr, &type, reinterpret_cast<BYTE*>(buf.data()), &size);
	s.type = type;
	if (type == REG_MULTI_SZ)
	{
		for (const wchar_t* p = buf.data(); *p; p += wcslen(p) + 1)
		{
			if (!s.text.empty())
				s.text += L'|';
			s.text += p;
		}
	}
	else
		s.text = buf.data();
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

// Audiosrv 에 기대는 서비스(예: RtkAudioUniversalService)가 돌고 있으면 중지가 거부됨
// → 돌고 있는 의존 서비스를 먼저 멈추고, Audiosrv 를 다시 켠 뒤 그 서비스들도 다시 켬
static bool RestartAudio()
{
	SC_HANDLE scm = OpenSCManagerW(nullptr, nullptr, SC_MANAGER_CONNECT);
	if (!scm)
		return false;
	SC_HANDLE svc = OpenServiceW(scm, L"Audiosrv",
		SERVICE_STOP | SERVICE_START | SERVICE_QUERY_STATUS | SERVICE_ENUMERATE_DEPENDENTS);
	bool ok = false;
	if (svc)
	{
		std::vector<std::wstring> dependents;
		DWORD need = 0, count = 0;
		EnumDependentServicesW(svc, SERVICE_ACTIVE, nullptr, 0, &need, &count);
		if (need)
		{
			std::vector<BYTE> buf(need);
			auto* list = reinterpret_cast<ENUM_SERVICE_STATUSW*>(buf.data());
			if (EnumDependentServicesW(svc, SERVICE_ACTIVE, list, need, &need, &count))
				for (DWORD i = 0; i < count; i++)
					dependents.push_back(list[i].lpServiceName);
		}
		SERVICE_STATUS st;
		for (const auto& name : dependents)
		{
			SC_HANDLE d = OpenServiceW(scm, name.c_str(), SERVICE_STOP | SERVICE_QUERY_STATUS);
			if (d)
			{
				ControlService(d, SERVICE_CONTROL_STOP, &st);
				WaitState(d, SERVICE_STOPPED);
				CloseServiceHandle(d);
			}
		}
		ControlService(svc, SERVICE_CONTROL_STOP, &st);
		WaitState(svc, SERVICE_STOPPED);
		ok = StartServiceW(svc, 0, nullptr) != FALSE && WaitState(svc, SERVICE_RUNNING);
		for (const auto& name : dependents)
		{
			SC_HANDLE d = OpenServiceW(scm, name.c_str(), SERVICE_START);
			if (d)
			{
				StartServiceW(d, 0, nullptr);
				CloseServiceHandle(d);
			}
		}
		CloseServiceHandle(svc);
	}
	CloseServiceHandle(scm);
	return ok;
}

static HRESULT CallDll(const std::wstring& dll, const char* fn)
{
	HMODULE m = LoadLibraryW(dll.c_str());
	if (!m)
		return HRESULT_FROM_WIN32(GetLastError());
	auto f = reinterpret_cast<HRESULT(STDAPICALLTYPE*)()>(GetProcAddress(m, fn));
	HRESULT hr = f ? f() : E_NOINTERFACE;
	FreeLibrary(m);
	return hr;
}

static int Install(const std::wstring& id, const std::wstring& srcDll)
{
	CreateDirectoryW(L"C:\\Program Files\\DDALKKAK_EQ", nullptr);
	CreateDirectoryW(kInstallDir, nullptr);
	CreateDirectoryW(kDataDir, nullptr);
	std::wstring dll = std::wstring(kInstallDir) + L"\\DdalkkakSpikeApo.dll";
	if (!CopyFileW(srcDll.c_str(), dll.c_str(), FALSE))
	{
		Log(L"FAIL copy DLL: %lu", GetLastError());
		return 1;
	}
	HRESULT hr = CallDll(dll, "DllRegisterServer");
	if (FAILED(hr))
	{
		Log(L"FAIL DllRegisterServer: 0x%08lx", hr);
		return 1;
	}
	Log(L"registered %s", dll.c_str());

	if (!EnablePrivilege(SE_RESTORE_NAME) || !EnablePrivilege(SE_BACKUP_NAME))
	{
		Log(L"FAIL privileges (run as administrator)");
		return 1;
	}
	std::wstring keyPath = std::wstring(kRender) + id + L"\\FxProperties";
	HKEY k;
	DWORD disp = 0;
	LSTATUS r = RegCreateKeyExW(HKEY_LOCAL_MACHINE, keyPath.c_str(), 0, nullptr, REG_OPTION_BACKUP_RESTORE,
		KEY_READ | KEY_WRITE, nullptr, &k, &disp);
	if (r != ERROR_SUCCESS)
	{
		Log(L"FAIL open FxProperties: %ld", r);
		return 1;
	}

	std::wstring bp = BackupPath(id);
	if (GetFileAttributesW(bp.c_str()) == INVALID_FILE_ATTRIBUTES)   // 처음 걸 때만 원래 상태 저장
	{
		FILE* f = nullptr;
		_wfopen_s(&f, bp.c_str(), L"w, ccs=UTF-8");
		if (!f)
		{
			Log(L"FAIL write backup");
			RegCloseKey(k);
			return 1;
		}
		fwprintf(f, L"created_key=%d\n", disp == REG_CREATED_NEW_KEY ? 1 : 0);
		for (const wchar_t* n : kNames)
		{
			Saved s = ReadValue(k, n);
			fwprintf(f, L"%s\t%lu\t%s\n", n, s.type, s.text.c_str());
		}
		fclose(f);
		Log(L"backup %s", bp.c_str());
	}

	Saved pre{REG_SZ, kPre}, post{REG_SZ, kPost}, mode{REG_MULTI_SZ, kDefaultMode};
	r = WriteValue(k, kNames[0], pre);
	if (r == ERROR_SUCCESS)
		r = WriteValue(k, kNames[1], post);
	if (r == ERROR_SUCCESS)
		r = WriteValue(k, kNames[2], mode);
	if (r == ERROR_SUCCESS)
		r = WriteValue(k, kNames[3], mode);
	RegCloseKey(k);
	if (r != ERROR_SUCCESS)
	{
		Log(L"FAIL write FxProperties: %ld", r);
		return 1;
	}
	Log(L"attached to %s (SFX=pre, MFX=post)", id.c_str());
	Log(RestartAudio() ? L"audio service restarted" : L"WARN audio service restart failed");
	return 0;
}

static int Uninstall(const std::wstring& id)
{
	if (!EnablePrivilege(SE_RESTORE_NAME) || !EnablePrivilege(SE_BACKUP_NAME))
	{
		Log(L"FAIL privileges (run as administrator)");
		return 1;
	}
	std::wstring bp = BackupPath(id);
	FILE* f = nullptr;
	_wfopen_s(&f, bp.c_str(), L"r, ccs=UTF-8");
	if (!f)
	{
		Log(L"FAIL no backup for this device: %s", bp.c_str());
		return 1;
	}
	int createdKey = 0;
	fwscanf_s(f, L"created_key=%d\n", &createdKey);
	std::wstring keyPath = std::wstring(kRender) + id + L"\\FxProperties";
	HKEY k;
	LSTATUS r = RegCreateKeyExW(HKEY_LOCAL_MACHINE, keyPath.c_str(), 0, nullptr, REG_OPTION_BACKUP_RESTORE,
		KEY_READ | KEY_WRITE, nullptr, &k, nullptr);
	if (r != ERROR_SUCCESS)
	{
		fclose(f);
		Log(L"FAIL open FxProperties: %ld", r);
		return 1;
	}
	wchar_t line[4096];
	while (fgetws(line, 4096, f))
	{
		std::wstring s(line);
		while (!s.empty() && (s.back() == L'\n' || s.back() == L'\r'))
			s.pop_back();
		size_t t1 = s.find(L'\t'), t2 = s.find(L'\t', t1 + 1);
		if (t1 == std::wstring::npos || t2 == std::wstring::npos)
			continue;
		Saved v{static_cast<DWORD>(_wtoi(s.substr(t1 + 1, t2 - t1 - 1).c_str())), s.substr(t2 + 1)};
		WriteValue(k, s.substr(0, t1).c_str(), v);
	}
	fclose(f);
	DWORD nSub = 0, nVal = 0;
	RegQueryInfoKeyW(k, nullptr, nullptr, nullptr, &nSub, nullptr, nullptr, &nVal, nullptr, nullptr, nullptr, nullptr);
	RegCloseKey(k);
	if (createdKey && nSub == 0 && nVal == 0)   // 우리가 만든 빈 키만 지움 (24H2 는 OS 가 하위 키를 넣기도 함)
		RegDeleteKeyExW(HKEY_LOCAL_MACHINE, keyPath.c_str(), KEY_WOW64_64KEY, 0);
	DeleteFileW(bp.c_str());
	Log(L"restored %s", id.c_str());

	Log(RestartAudio() ? L"audio service restarted" : L"WARN audio service restart failed");
	std::wstring dll = std::wstring(kInstallDir) + L"\\DdalkkakSpikeApo.dll";
	CallDll(dll, "DllUnregisterServer");
	if (!DeleteFileW(dll.c_str()))
		MoveFileExW(dll.c_str(), nullptr, MOVEFILE_DELAY_UNTIL_REBOOT);
	RemoveDirectoryW(kInstallDir);
	RemoveDirectoryW(L"C:\\Program Files\\DDALKKAK_EQ");
	Log(L"unregistered and removed DLL");
	return 0;
}

int wmain(int argc, wchar_t** argv)
{
	if (argc >= 4 && wcscmp(argv[1], L"install") == 0)
		return Install(argv[2], argv[3]);
	if (argc >= 3 && wcscmp(argv[1], L"uninstall") == 0)
		return Uninstall(argv[2]);
	Log(L"usage: SpikeInstall install <endpoint-id> <dll> | uninstall <endpoint-id>");
	return 2;
}
