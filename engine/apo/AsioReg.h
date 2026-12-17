// ASIO 드라이버 등록 (레지스트리만 — ASIO SDK 안 씀). 설치 도구와 DdkAsio.dll 이 같이 씀.
//   HKLM\SOFTWARE\ASIO\<이름>                 {CLSID, Description}   재생 프로그램이 보는 목록
//   HKLM\SOFTWARE\Classes\CLSID\<감싼 것>     InprocServer32 = DdkAsio.dll
//   HKLM\SOFTWARE\DDALKKAK_EQ\Asio\<감싼 것>  {Target = 원래 CLSID, Name = 원래 이름}
#pragma once

#include <windows.h>
#include <objbase.h>

#include <string>
#include <vector>

namespace ddk
{
inline constexpr wchar_t kAsioRoot[] = L"SOFTWARE\\ASIO";
inline constexpr wchar_t kAsioOurs[] = L"SOFTWARE\\DDALKKAK_EQ\\Asio";
inline constexpr wchar_t kAsioSuffix[] = L" (DDALKKAK EQ)";

struct AsioDriver
{
	std::wstring name, clsid;   // 원래 드라이버
	std::wstring wrapper;       // 우리가 감싼 것의 CLSID (= 앱에서 장치 id)
	bool attached = false;
	bool present = true;        // 원래 드라이버가 아직 있는지
};

inline std::wstring RegText(HKEY root, const std::wstring& key, const wchar_t* value)
{
	wchar_t buf[1024];
	DWORD size = sizeof(buf);
	return RegGetValueW(root, key.c_str(), value, RRF_RT_REG_SZ, nullptr, buf, &size) == ERROR_SUCCESS ? buf : L"";
}

inline bool RegPutText(const std::wstring& key, const wchar_t* value, const std::wstring& text)
{
	return RegSetKeyValueW(HKEY_LOCAL_MACHINE, key.c_str(), value, REG_SZ, text.c_str(),
		static_cast<DWORD>((text.size() + 1) * sizeof(wchar_t))) == ERROR_SUCCESS;
}

inline std::wstring AsioWrapperId(const std::wstring& target)   // 같은 드라이버면 늘 같은 id
{
	CLSID c;
	if (FAILED(CLSIDFromString(target.c_str(), &c)))
		return L"";
	c.Data1 ^= 0xDDA1EC09u;
	c.Data4[7] ^= 0x2A;
	wchar_t s[64];
	StringFromGUID2(c, s, 64);
	return s;
}

inline std::vector<std::wstring> SubKeys(const wchar_t* path)
{
	std::vector<std::wstring> out;
	HKEY k;
	if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, path, 0, KEY_READ, &k) != ERROR_SUCCESS)
		return out;
	wchar_t name[256];
	for (DWORD i = 0;; i++)
	{
		DWORD n = 256;
		if (RegEnumKeyExW(k, i, name, &n, nullptr, nullptr, nullptr, nullptr) != ERROR_SUCCESS)
			break;
		out.push_back(name);
	}
	RegCloseKey(k);
	return out;
}

inline std::vector<AsioDriver> AsioDrivers()
{
	std::vector<AsioDriver> out;
	const std::wstring ours = std::wstring(kAsioOurs) + L"\\";
	std::vector<std::wstring> wrappers = SubKeys(kAsioOurs);
	auto isWrapper = [&](const std::wstring& id) {
		for (auto& w : wrappers)
			if (_wcsicmp(w.c_str(), id.c_str()) == 0)
				return true;
		return false;
	};
	for (auto& name : SubKeys(kAsioRoot))
	{
		AsioDriver d;
		d.name = name;
		d.clsid = RegText(HKEY_LOCAL_MACHINE, std::wstring(kAsioRoot) + L"\\" + name, L"CLSID");
		d.wrapper = AsioWrapperId(d.clsid);
		if (d.wrapper.empty() || isWrapper(d.clsid) || name.find(L"(EQ APO XT)") != std::wstring::npos)
			continue;   // 우리가 감싼 것 · 다른 EQ 가 감싼 것 (EQ 가 두 번 걸림)
		d.attached = isWrapper(d.wrapper);
		out.push_back(d);
	}
	for (auto& w : wrappers)   // 원래 드라이버가 지워진 것도 보여 줘서 뺄 수 있게
	{
		bool seen = false;
		for (auto& d : out)
			seen = seen || _wcsicmp(d.wrapper.c_str(), w.c_str()) == 0;
		if (!seen)
			out.push_back({RegText(HKEY_LOCAL_MACHINE, ours + w, L"Name"), RegText(HKEY_LOCAL_MACHINE, ours + w, L"Target"),
				w, true, false});
	}
	return out;
}

inline bool AsioRegister(const AsioDriver& d, const std::wstring& dll)
{
	const std::wstring name = d.name + kAsioSuffix;
	const std::wstring cls = L"SOFTWARE\\Classes\\CLSID\\" + d.wrapper;
	const std::wstring own = std::wstring(kAsioOurs) + L"\\" + d.wrapper;
	const std::wstring list = std::wstring(kAsioRoot) + L"\\" + name;
	return RegPutText(own, L"Target", d.clsid) && RegPutText(own, L"Name", d.name) && RegPutText(cls, nullptr, name) &&
		RegPutText(cls + L"\\InprocServer32", nullptr, dll) && RegPutText(cls + L"\\InprocServer32", L"ThreadingModel", L"Both") &&
		RegPutText(list, L"CLSID", d.wrapper) && RegPutText(list, L"Description", name);
}

inline void AsioUnregister(const AsioDriver& d)
{
	RegDeleteTreeW(HKEY_LOCAL_MACHINE, (std::wstring(kAsioRoot) + L"\\" + d.name + kAsioSuffix).c_str());
	RegDeleteTreeW(HKEY_LOCAL_MACHINE, (L"SOFTWARE\\Classes\\CLSID\\" + d.wrapper).c_str());
	RegDeleteTreeW(HKEY_LOCAL_MACHINE, (std::wstring(kAsioOurs) + L"\\" + d.wrapper).c_str());
}
}  // namespace ddk
