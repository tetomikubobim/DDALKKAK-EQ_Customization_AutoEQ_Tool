#include "Text.h"

#include <windows.h>

#include <cmath>
#include <cstdio>
#include <cwctype>
#include <fstream>
#include <sstream>

namespace ddk
{
std::wstring Trim(const std::wstring& s)
{
	size_t a = 0, b = s.size();
	while (a < b && (iswspace(s[a]) || s[a] == 0xFEFF || s[a] == 0xA0))
		a++;
	while (b > a && (iswspace(s[b - 1]) || s[b - 1] == 0xA0))
		b--;
	return s.substr(a, b - a);
}

std::wstring Lower(const std::wstring& s)
{
	std::wstring r(s);
	for (auto& c : r)
		c = static_cast<wchar_t>(towlower(c));
	return r;
}

std::wstring Upper(const std::wstring& s)
{
	std::wstring r(s);
	for (auto& c : r)
		c = static_cast<wchar_t>(towupper(c));
	return r;
}

std::vector<std::wstring> SplitWs(const std::wstring& s)
{
	std::vector<std::wstring> out;
	std::wstring cur;
	for (wchar_t c : s)
	{
		if (iswspace(c))
		{
			if (!cur.empty())
				out.push_back(cur), cur.clear();
		}
		else
			cur += c;
	}
	if (!cur.empty())
		out.push_back(cur);
	return out;
}

std::vector<std::wstring> Split(const std::wstring& s, wchar_t sep)
{
	std::vector<std::wstring> out;
	size_t start = 0;
	while (true)
	{
		size_t p = s.find(sep, start);
		out.push_back(s.substr(start, p == std::wstring::npos ? std::wstring::npos : p - start));
		if (p == std::wstring::npos)
			break;
		start = p + 1;
	}
	return out;
}

bool StartsWith(const std::wstring& s, const std::wstring& prefix)
{
	return s.size() >= prefix.size() && s.compare(0, prefix.size(), prefix) == 0;
}

bool EndsWith(const std::wstring& s, const std::wstring& suffix)
{
	return s.size() >= suffix.size() && s.compare(s.size() - suffix.size(), suffix.size(), suffix) == 0;
}

static _locale_t CLocale()
{
	static _locale_t loc = _create_locale(LC_NUMERIC, "C");
	return loc;
}

bool ReadNumber(const std::wstring& s, size_t& pos, double& out)
{
	size_t p = pos;
	while (p < s.size() && (s[p] == L' ' || s[p] == L'\t'))
		p++;
	size_t start = p;
	if (p < s.size() && (s[p] == L'+' || s[p] == L'-'))
		p++;
	bool digits = false;
	while (p < s.size() && iswdigit(s[p]))
		p++, digits = true;
	if (p < s.size() && s[p] == L'.')
	{
		p++;
		while (p < s.size() && iswdigit(s[p]))
			p++, digits = true;
	}
	if (!digits)
		return false;
	if (p < s.size() && (s[p] == L'e' || s[p] == L'E'))
	{
		size_t q = p + 1;
		if (q < s.size() && (s[q] == L'+' || s[q] == L'-'))
			q++;
		if (q < s.size() && iswdigit(s[q]))
		{
			while (q < s.size() && iswdigit(s[q]))
				q++;
			p = q;
		}
	}
	std::wstring num = s.substr(start, p - start);
	out = _wcstod_l(num.c_str(), nullptr, CLocale());
	pos = p;
	return true;
}

bool ParseNumber(const std::wstring& s, double& out)
{
	size_t pos = 0;
	if (!ReadNumber(s, pos, out))
		return false;
	while (pos < s.size() && iswspace(s[pos]))
		pos++;
	return pos == s.size();
}

std::wstring FormatNumber(double v)
{
	if (std::isfinite(v) && v == std::floor(v) && std::fabs(v) < 1e15)
	{
		wchar_t b[32];
		swprintf_s(b, L"%.0f", v);
		return b;
	}
	wchar_t b[64];
	for (int prec = 6; prec <= 17; prec++)
	{
		_swprintf_s_l(b, 64, L"%.*g", CLocale(), prec, v);
		if (_wcstod_l(b, nullptr, CLocale()) == v)
			break;
	}
	return b;
}

std::string ToUtf8(const std::wstring& s)
{
	if (s.empty())
		return {};
	int n = WideCharToMultiByte(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0, nullptr, nullptr);
	std::string r(n, '\0');
	WideCharToMultiByte(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), r.data(), n, nullptr, nullptr);
	return r;
}

std::wstring FromUtf8(const std::string& s)
{
	if (s.empty())
		return {};
	int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
	std::wstring r(n, L'\0');
	MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), r.data(), n);
	return r;
}

bool ReadTextFile(const std::wstring& path, std::wstring& out)
{
	HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
		OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (h == INVALID_HANDLE_VALUE)
		return false;
	LARGE_INTEGER size;
	if (!GetFileSizeEx(h, &size) || size.QuadPart > 64LL * 1024 * 1024)
	{
		CloseHandle(h);
		return false;
	}
	std::string bytes(static_cast<size_t>(size.QuadPart), '\0');
	DWORD got = 0;
	BOOL ok = bytes.empty() || ReadFile(h, bytes.data(), static_cast<DWORD>(bytes.size()), &got, nullptr);
	CloseHandle(h);
	if (!ok)
		return false;
	bytes.resize(got);
	// UTF-16 LE BOM
	if (bytes.size() >= 2 && static_cast<unsigned char>(bytes[0]) == 0xFF && static_cast<unsigned char>(bytes[1]) == 0xFE)
	{
		out.assign(reinterpret_cast<const wchar_t*>(bytes.data() + 2), (bytes.size() - 2) / 2);
		return true;
	}
	size_t skip = (bytes.size() >= 3 && bytes.compare(0, 3, "\xEF\xBB\xBF") == 0) ? 3 : 0;
	const char* p = bytes.data() + skip;
	int len = static_cast<int>(bytes.size() - skip);
	if (len == 0)
	{
		out.clear();
		return true;
	}
	int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, p, len, nullptr, 0);
	UINT cp = CP_UTF8;
	DWORD flags = MB_ERR_INVALID_CHARS;
	if (n == 0)   // UTF-8 이 아님 → ANSI (한국어 윈도우면 CP949)
	{
		cp = CP_ACP;
		flags = 0;
		n = MultiByteToWideChar(cp, flags, p, len, nullptr, 0);
	}
	out.assign(n, L'\0');
	MultiByteToWideChar(cp, flags, p, len, out.data(), n);
	return true;
}

std::vector<std::wstring> SplitLines(const std::wstring& text)
{
	std::vector<std::wstring> lines;
	std::wstring cur;
	for (size_t i = 0; i < text.size(); i++)
	{
		wchar_t c = text[i];
		if (c == L'\r' || c == L'\n')
		{
			lines.push_back(cur);
			cur.clear();
			if (c == L'\r' && i + 1 < text.size() && text[i + 1] == L'\n')
				i++;
		}
		else
			cur += c;
	}
	if (!cur.empty())
		lines.push_back(cur);
	return lines;
}

std::wstring ExpandEnv(const std::wstring& s)
{
	if (s.find(L'%') == std::wstring::npos)
		return s;
	DWORD n = ExpandEnvironmentStringsW(s.c_str(), nullptr, 0);
	if (n == 0)
		return s;
	std::wstring r(n, L'\0');
	ExpandEnvironmentStringsW(s.c_str(), r.data(), n);
	r.resize(wcslen(r.c_str()));
	return r;
}

std::wstring Unquote(const std::wstring& s)
{
	std::wstring t = Trim(s);
	if (t.size() >= 2 && t.front() == L'"' && t.back() == L'"')
		return t.substr(1, t.size() - 2);
	return t;
}

std::wstring DirOf(const std::wstring& path)
{
	size_t p = path.find_last_of(L"\\/");
	return p == std::wstring::npos ? std::wstring() : path.substr(0, p);
}

bool IsAbsolutePath(const std::wstring& path)
{
	return (path.size() >= 2 && path[1] == L':') || StartsWith(path, L"\\\\") || StartsWith(path, L"//");
}

std::wstring ResolvePath(const std::wstring& baseDir, const std::wstring& path)
{
	std::wstring p = ExpandEnv(Unquote(path));
	for (auto& c : p)
		if (c == L'/')
			c = L'\\';
	if (!IsAbsolutePath(p) && !baseDir.empty())
		p = baseDir + L"\\" + p;
	wchar_t full[4096];
	DWORD n = GetFullPathNameW(p.c_str(), 4096, full, nullptr);
	return (n > 0 && n < 4096) ? std::wstring(full) : p;
}

bool IsNetworkPath(const std::wstring& path)
{
	if (StartsWith(path, L"\\\\?\\") && path.size() >= 6 && path[5] == L':')
		return false;   // \\?\C:\ 는 로컬
	if (StartsWith(path, L"\\\\"))
		return true;
	if (path.size() >= 2 && path[1] == L':')
	{
		wchar_t root[4] = {path[0], L':', L'\\', 0};
		return GetDriveTypeW(root) == DRIVE_REMOTE;
	}
	return false;
}
}  // namespace ddk
