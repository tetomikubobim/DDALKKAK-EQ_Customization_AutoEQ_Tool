#include "Plugin.h"

#include "Vst2Host.h"
#include "Vst3Host.h"

#include <windows.h>

#include <cstring>
#include <cwctype>

namespace ddk
{
void Plugin::PassThrough(const float* const* in, float* const* out, int frames)
{
	for (int c = 0; c < outCh_; c++)
	{
		if (c < inCh_ && in[c] != out[c])
			memcpy(out[c], in[c], sizeof(float) * static_cast<size_t>(frames));
		else if (c >= inCh_)
			memset(out[c], 0, sizeof(float) * static_cast<size_t>(frames));
	}
}

std::unique_ptr<Plugin> OpenPlugin(const std::wstring& path, std::wstring& err)
{
	// .vst3 이 이름 안 어디에 있든 (묶음 폴더 · 안쪽 파일) VST3
	std::wstring low = path;
	for (auto& c : low)
		c = static_cast<wchar_t>(towlower(c));
	std::unique_ptr<Plugin> p;
	if (low.find(L".vst3") != std::wstring::npos)
		p = std::make_unique<Vst3Plugin>();
	else
		p = std::make_unique<Vst2Plugin>();
	if (!p->Load(path, err))
		return nullptr;
	return p;
}

int VstLayoutChannels(const std::wstring& n)
{
	static const struct
	{
		const wchar_t* name;
		int ch;
	} t[] = {{L"Mono", 1}, {L"Stereo", 2}, {L"4.0", 4}, {L"4.1", 5}, {L"5.0", 5}, {L"5.1", 6}, {L"6.1", 7},
		{L"7.1", 8}, {L"7.1.2", 10}, {L"7.1.4", 12}, {L"13.1", 14}};
	if (_wcsicmp(n.c_str(), L"Auto") == 0)
		return -1;
	for (auto& x : t)
		if (_wcsicmp(n.c_str(), x.name) == 0)
			return x.ch;
	return 0;
}

bool Base64Decode(const std::wstring& text, std::vector<uint8_t>& out)
{
	out.clear();
	unsigned buf = 0;
	int bits = 0;
	for (wchar_t c : text)
	{
		int v;
		if (c >= L'A' && c <= L'Z')
			v = c - L'A';
		else if (c >= L'a' && c <= L'z')
			v = c - L'a' + 26;
		else if (c >= L'0' && c <= L'9')
			v = c - L'0' + 52;
		else if (c == L'+' || c == L'-')
			v = 62;
		else if (c == L'/' || c == L'_')
			v = 63;
		else if (c == L'=' || iswspace(c))
			continue;
		else
			return false;
		buf = (buf << 6) | static_cast<unsigned>(v);
		bits += 6;
		if (bits >= 8)
		{
			bits -= 8;
			out.push_back(static_cast<uint8_t>((buf >> bits) & 0xFF));
		}
	}
	return true;
}

std::wstring Base64Encode(const std::vector<uint8_t>& d)
{
	static const wchar_t* a = L"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
	std::wstring s;
	size_t i = 0;
	for (; i + 2 < d.size(); i += 3)
	{
		unsigned v = (d[i] << 16) | (d[i + 1] << 8) | d[i + 2];
		s += a[(v >> 18) & 63], s += a[(v >> 12) & 63], s += a[(v >> 6) & 63], s += a[v & 63];
	}
	if (i < d.size())
	{
		unsigned v = d[i] << 16;
		if (i + 1 < d.size())
			v |= d[i + 1] << 8;
		s += a[(v >> 18) & 63], s += a[(v >> 12) & 63];
		s += i + 1 < d.size() ? a[(v >> 6) & 63] : L'=';
		s += L'=';
	}
	return s;
}
}  // namespace ddk
