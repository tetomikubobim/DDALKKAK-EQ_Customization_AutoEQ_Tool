// 엔진 DLL · 설치 도구 · 앱이 함께 쓰는 이름들
#pragma once

#include <windows.h>

#include <string>

namespace ddk
{
// {0079F899-7E0B-43D1-87CB-7BE64DCC14B8} 믹스 전 (SFX)
inline constexpr CLSID CLSID_DdkPreMix = {0x0079f899, 0x7e0b, 0x43d1, {0x87, 0xcb, 0x7b, 0xe6, 0x4d, 0xcc, 0x14, 0xb8}};
// {0471EA9B-0BF1-4501-8C36-1E7071877AA0} 믹스 후 (MFX)
inline constexpr CLSID CLSID_DdkPostMix = {0x0471ea9b, 0x0bf1, 0x4501, {0x8c, 0x36, 0x1e, 0x70, 0x71, 0x87, 0x7a, 0xa0}};

inline constexpr wchar_t kPreMixClsidText[] = L"{0079F899-7E0B-43D1-87CB-7BE64DCC14B8}";
inline constexpr wchar_t kPostMixClsidText[] = L"{0471EA9B-0BF1-4501-8C36-1E7071877AA0}";

inline constexpr wchar_t kRegKey[] = L"SOFTWARE\\DDALKKAK_EQ";   // HKLM
inline constexpr wchar_t kRegConfigPath[] = L"ConfigPath";
inline constexpr wchar_t kRegInstallPath[] = L"InstallPath";

inline std::wstring ProgramDataDir()
{
	wchar_t buf[MAX_PATH];
	DWORD n = GetEnvironmentVariableW(L"ProgramData", buf, MAX_PATH);
	std::wstring root = (n > 0 && n < MAX_PATH) ? std::wstring(buf) : std::wstring(L"C:\\ProgramData");
	return root + L"\\DDALKKAK_EQ";
}

// 설정 파일: 환경변수 DDK_CONFIG_PATH (시험용) → 레지스트리 ConfigPath → ProgramData\DDALKKAK_EQ\config\config.txt
inline std::wstring ConfigPath()
{
	wchar_t buf[2048];
	DWORD n = GetEnvironmentVariableW(L"DDK_CONFIG_PATH", buf, 2048);
	if (n > 0 && n < 2048)
		return buf;
	DWORD size = sizeof(buf);
	if (RegGetValueW(HKEY_LOCAL_MACHINE, kRegKey, kRegConfigPath, RRF_RT_REG_SZ, nullptr, buf, &size) == ERROR_SUCCESS)
		return buf;
	return ProgramDataDir() + L"\\config\\config.txt";
}

// 상태 파일 폴더 (앱이 읽어 오류·적용 상태를 보여 줌)
inline std::wstring StatusDir()
{
	wchar_t buf[2048];
	DWORD n = GetEnvironmentVariableW(L"DDK_STATUS_DIR", buf, 2048);
	if (n > 0 && n < 2048)
		return buf;
	return ProgramDataDir() + L"\\status";
}
}  // namespace ddk
