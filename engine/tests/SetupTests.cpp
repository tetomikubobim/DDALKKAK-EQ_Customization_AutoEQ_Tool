// 설치 도구의 장치 걸기 · 되돌리기 시험. 진짜 HKLM 대신 HKCU 아래 임시 키, ProgramData 대신 임시 폴더를 씀 (관리자 권한 불필요).
#include <windows.h>
#include <objbase.h>

static HKEY g_root;
#undef HKEY_LOCAL_MACHINE
#define HKEY_LOCAL_MACHINE g_root
#undef REG_OPTION_BACKUP_RESTORE
#define REG_OPTION_BACKUP_RESTORE 0
#define AdjustTokenPrivileges(...) (SetLastError(0), TRUE)
#define wmain SetupMain
#include "../setup/DdkSetup.cpp"
#undef wmain

static int g_ok, g_bad;
static void Check(bool c, const wchar_t* what)
{
	c ? g_ok++ : g_bad++;
	if (!c)
		wprintf(L"FAIL %s\n", what);
}

static const std::wstring kId = L"{11111111-2222-3333-4444-555555555555}";
static std::wstring FxPath() { return std::wstring(kRender) + kId + L"\\FxProperties"; }

static std::wstring Get(const wchar_t* name)
{
	return RegText(g_root, FxPath(), name);
}

static std::wstring GetMode(const wchar_t* name)
{
	HKEY k;
	if (RegOpenKeyExW(g_root, FxPath().c_str(), 0, KEY_READ, &k) != ERROR_SUCCESS)
		return L"";
	std::wstring s = ReadValue(k, name).text;
	RegCloseKey(k);
	return s;
}

static void Device(const wchar_t* sfx, const wchar_t* efx)   // 장치를 새로 만듦
{
	RegDeleteTreeW(g_root, (std::wstring(kRender) + kId).c_str());
	DeleteFileW(BackupPath(kId).c_str());
	HKEY k;
	RegCreateKeyExW(g_root, FxPath().c_str(), 0, nullptr, 0, KEY_ALL_ACCESS, nullptr, &k, nullptr);
	Saved mode{REG_MULTI_SZ, kDefaultMode};
	if (sfx)
		WriteValue(k, kFx[2], Saved{REG_SZ, sfx}), WriteValue(k, kModes[0], mode);
	if (efx)
		WriteValue(k, kFx[4], Saved{REG_SZ, efx}), WriteValue(k, kModes[2], mode);
	RegCloseKey(k);
}

static void Put(const wchar_t* name, const wchar_t* v)
{
	RegPutText(FxPath(), name, v);
}

static void EqApo(bool installed, const std::wstring& file)
{
	std::wstring key = std::wstring(L"SOFTWARE\\Classes\\CLSID\\") + kEqApo[0];
	if (installed)
		RegPutText(key + L"\\InprocServer32", nullptr, file);
	else
		RegDeleteTreeW(g_root, key.c_str());
}

int main()
{
	wchar_t tmp[MAX_PATH], exe[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	GetModuleFileNameW(nullptr, exe, MAX_PATH);
	const std::wstring dir = std::wstring(tmp) + L"ddk_setup_" + std::to_wstring(GetCurrentProcessId());
	const std::wstring key = L"Software\\DDK_SetupTest_" + std::to_wstring(GetCurrentProcessId());
	CreateDirectoryW(dir.c_str(), nullptr);
	SetEnvironmentVariableW(L"ProgramData", dir.c_str());
	CreateDirectoryW(ProgramDataDir().c_str(), nullptr);
	CreateDirectoryW((ProgramDataDir() + L"\\backup").c_str(), nullptr);
	if (RegCreateKeyExW(HKEY_CURRENT_USER, key.c_str(), 0, nullptr, 0, KEY_ALL_ACCESS, nullptr, &g_root, nullptr) != ERROR_SUCCESS)
		return 1;
	_wfopen_s(&g_out, (dir + L"\\out.txt").c_str(), L"wb");
	const wchar_t *eqPre = kEqApo[0], *eqPost = kEqApo[1], *other = L"{C9453E73-8C5C-4463-9984-AF8BAB2F5447}";

	// 그대로 되돌리기
	EqApo(true, exe);
	Device(eqPre, eqPost);
	Check(Attach(kId, L"sfx-mfx", false) == 0 && Get(kFx[2]) == kPreMixClsidText && Get(kFx[3]) == kPostMixClsidText && Get(kFx[4]).empty(),
		L"attach replaces Equalizer APO");
	Check(Detach(kId, false) == 0 && Get(kFx[2]) == eqPre && Get(kFx[4]) == eqPost && GetMode(kModes[0]) == kDefaultMode, L"detach brings it back");
	Check(GetFileAttributesW(BackupPath(kId).c_str()) == INVALID_FILE_ATTRIBUTES, L"backup removed");

	// 걸어 둔 사이 Equalizer APO 를 지움 → 빈 상태로
	Attach(kId, L"sfx-mfx", false);
	EqApo(false, L"");
	Check(Detach(kId, false) == 0 && Get(kFx[2]).empty() && Get(kFx[3]).empty() && Get(kFx[4]).empty(), L"removed Equalizer APO is not restored");
	Check(GetMode(kModes[0]).empty() && GetMode(kModes[1]).empty() && GetMode(kModes[2]).empty(), L"its modes are cleared too");
	EqApo(true, L"C:\\nowhere\\EqualizerAPO.dll");
	Check(!EqApoAlive(), L"registered but the file is gone");
	EqApo(true, L"\"" + std::wstring(exe) + L"\"");
	Check(EqApoAlive() && Owner(eqPre) == L"equalizerapo", L"quoted path");

	// 드라이버 효과는 그대로 되돌림
	EqApo(false, L"");
	Device(other, eqPost);
	Attach(kId, L"sfx-mfx", false);
	Check(Detach(kId, false) == 0 && Get(kFx[2]) == other && GetMode(kModes[0]) == kDefaultMode && Get(kFx[4]).empty(), L"driver effects restored");

	// Equalizer APO 가 다시 가져감 → 해제해도 안 건드림, 다시 걸면 지금 상태를 기억
	EqApo(true, exe);
	Device(nullptr, nullptr);
	Attach(kId, L"sfx-mfx", false);
	Put(kFx[2], eqPre), Put(kFx[3], eqPost);
	Attach(kId, L"sfx-mfx", false);
	Check(Detach(kId, false) == 0 && Get(kFx[2]) == eqPre && Get(kFx[3]) == eqPost, L"re-attach remembers the program that took over");
	Attach(kId, L"sfx-mfx", false);
	Put(kFx[2], eqPre), Put(kFx[3], eqPost);
	Check(Detach(kId, false) == 0 && Get(kFx[2]) == eqPre && Get(kFx[3]) == eqPost, L"detach leaves the other program alone");

	// 걸려 있는데 또 걸어도 처음 상태를 기억
	Device(other, nullptr);
	Attach(kId, L"sfx-mfx", false);
	Attach(kId, L"sfx-efx", false);
	Check(Get(kFx[4]) == kPostMixClsidText && Detach(kId, false) == 0 && Get(kFx[2]) == other && Get(kFx[4]).empty(), L"attach twice keeps the first state");

	fclose(g_out);
	g_out = nullptr;
	RegCloseKey(g_root);
	RegDeleteTreeW(HKEY_CURRENT_USER, key.c_str());
	DeleteFileW((dir + L"\\out.txt").c_str());
	RemoveDirectoryW((ProgramDataDir() + L"\\backup").c_str());
	RemoveDirectoryW(ProgramDataDir().c_str());
	RemoveDirectoryW(dir.c_str());
	wprintf(L"%d passed, %d failed\n", g_ok, g_bad);
	return g_bad ? 1 : 0;
}
