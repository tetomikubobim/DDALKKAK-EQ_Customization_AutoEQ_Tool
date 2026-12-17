#include "Vst2Host.h"

#include "Vst2Abi.h"

#include <windows.h>

#include <algorithm>
#include <cstring>
#include <cwctype>

namespace ddk
{
using namespace v2;

struct Vst2Plugin::Impl
{
	HMODULE dll = nullptr;
	Effect* fx = nullptr;
	bool opened = false, on = false;
	double sampleRate = 48000;
	int maxFrames = 512;
	TimeInfo time = {};
	Vst2Plugin* owner = nullptr;
	bool editorOpen = false;
};

namespace
{
thread_local Vst2Plugin::Impl* t_loading = nullptr;   // 진입 함수 안에서는 fx 가 아직 없음
thread_local bool t_audio = false;

Vst2Plugin::Impl* ImplOf(Effect* fx)
{
	if (fx && fx->hostData1)
		return reinterpret_cast<Vst2Plugin::Impl*>(fx->hostData1);
	return t_loading;
}

void CopyStr(void* dst, const char* s, size_t cap)
{
	if (dst)
		strncpy_s(static_cast<char*>(dst), cap, s, _TRUNCATE);
}

intptr_t __cdecl Host(Effect* fx, int32_t op, int32_t index, intptr_t value, void* ptr, float)
{
	Vst2Plugin::Impl* d = ImplOf(fx);
	switch (op)
	{
	case HostVersion:
		return 2400;
	case HostGetSampleRate:
		return d ? static_cast<intptr_t>(d->sampleRate) : 48000;
	case HostGetBlockSize:
		return d ? d->maxFrames : 512;
	case HostGetTime:
		return d ? reinterpret_cast<intptr_t>(&d->time) : 0;
	case HostGetCurrentProcessLevel:
		return t_audio ? 2 : 1;   // 2 = 실시간 오디오 스레드, 1 = 일반
	case HostGetAutomationState:
		return 1;                 // 꺼짐
	case HostGetVendorString:
		CopyStr(ptr, "DDALKKAK EQ", 64);
		return 1;
	case HostGetProductString:
		CopyStr(ptr, "DDALKKAK EQ engine", 64);
		return 1;
	case HostGetVendorVersion:
		return 2000;
	case HostGetLanguage:
		return 1;                 // 영어
	case HostCanDo:
		return 0;                 // 모름 (이벤트·창 크기 등은 지원 안 함)
	case HostSizeWindow:
		if (d && d->owner && d->owner->onResize)
			d->owner->onResize(index, static_cast<int>(value));
		return 1;
	case HostIoChanged:
	case HostUpdateDisplay:
		return 1;
	default:
		return 0;
	}
}

// SEH 래퍼 (C++ 객체 풀기가 없는 곳에서만 __try 가능)
bool SafeReplacing(Effect* fx, float** in, float** out, int32_t frames)
{
	__try
	{
		fx->processReplacing(fx, in, out, frames);
		return true;
	}
	__except (EXCEPTION_EXECUTE_HANDLER)
	{
		return false;
	}
}

Effect* SafeEntry(EntryFn f, bool& crashed)
{
	__try
	{
		return f(&Host);
	}
	__except (EXCEPTION_EXECUTE_HANDLER)
	{
		crashed = true;
		return nullptr;
	}
}

intptr_t SafeDispatch(Effect* fx, int32_t op, int32_t index, intptr_t value, void* ptr, float opt, bool& crashed)
{
	__try
	{
		return fx->dispatcher(fx, op, index, value, ptr, opt);
	}
	__except (EXCEPTION_EXECUTE_HANDLER)
	{
		crashed = true;
		return 0;
	}
}

std::wstring FromAnsi(const char* s)
{
	int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s, -1, nullptr, 0);
	UINT cp = n > 0 ? CP_UTF8 : CP_ACP;
	n = MultiByteToWideChar(cp, 0, s, -1, nullptr, 0);
	std::wstring w(n > 0 ? n - 1 : 0, L'\0');
	if (n > 1)
		MultiByteToWideChar(cp, 0, s, -1, w.data(), n);
	return w;
}

std::wstring Trimmed(std::wstring s)
{
	while (!s.empty() && iswspace(s.back()))
		s.pop_back();
	size_t i = 0;
	while (i < s.size() && iswspace(s[i]))
		i++;
	return s.substr(i);
}
}  // namespace

Vst2Plugin::Vst2Plugin() : d_(new Impl())
{
	d_->owner = this;
}

Vst2Plugin::~Vst2Plugin()
{
	Impl& d = *d_;
	bool crashed = false;
	CloseEditor();
	if (d.fx)
	{
		if (d.on)
		{
			SafeDispatch(d.fx, OpStopProcess, 0, 0, nullptr, 0, crashed);
			SafeDispatch(d.fx, OpMainsChanged, 0, 0, nullptr, 0, crashed);
		}
		if (d.opened)
			SafeDispatch(d.fx, OpClose, 0, 0, nullptr, 0, crashed);   // 플러그인이 스스로 지움
	}
	if (d.dll)
		FreeLibrary(d.dll);
}

bool Vst2Plugin::Load(const std::wstring& path, std::wstring& err)
{
	Impl& d = *d_;
	d.dll = LoadLibraryExW(path.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
	if (!d.dll)
	{
		err = L"cannot load plug-in " + path + L" (error " + std::to_wstring(GetLastError()) + L")";
		return false;
	}
	auto entry = reinterpret_cast<EntryFn>(GetProcAddress(d.dll, "VSTPluginMain"));
	if (!entry)
		entry = reinterpret_cast<EntryFn>(GetProcAddress(d.dll, "main"));
	if (!entry)
	{
		err = L"not a VST plug-in (no VSTPluginMain): " + path;
		return false;
	}
	t_loading = &d;
	bool crashedEntry = false;
	d.fx = SafeEntry(entry, crashedEntry);
	t_loading = nullptr;
	if (!d.fx || d.fx->magic != kMagic)
	{
		err = std::wstring(L"VST2 plug-in did not start (") +
			(crashedEntry ? L"crashed" : !d.fx ? L"refused - missing license or companion software?" : L"bad header") + L"): " + path;
		d.fx = nullptr;
		return false;
	}
	d.fx->hostData1 = reinterpret_cast<intptr_t>(&d);
	if (d.fx->flags & kFlagIsSynth)
	{
		err = L"instrument plug-ins are not supported: " + path;
		return false;
	}
	bool crashed = false;
	SafeDispatch(d.fx, OpOpen, 0, 0, nullptr, 0, crashed);
	d.opened = true;
	if (crashed)
	{
		err = L"VST2 plug-in crashed while opening: " + path;
		return false;
	}
	char buf[256] = {};
	SafeDispatch(d.fx, OpGetEffectName, 0, 0, buf, 0, crashed);
	if (!buf[0])
		SafeDispatch(d.fx, OpGetProductString, 0, 0, buf, 0, crashed);
	name_ = buf[0] ? FromAnsi(buf) : path.substr(path.find_last_of(L"\\/") + 1);
	inCh_ = d.fx->numInputs;
	outCh_ = d.fx->numOutputs;
	return true;
}

bool Vst2Plugin::SetState(const std::vector<uint8_t>& data, std::wstring& err)
{
	Impl& d = *d_;
	if (!d.fx)
		return false;
	if (!(d.fx->flags & kFlagProgramChunks))
	{
		err = L"this VST2 plug-in does not take ChunkData (use parameters)";
		return false;
	}
	bool crashed = false;
	std::vector<uint8_t> copy = data;   // 플러그인이 고쳐 쓸 수도 있으니 사본
	SafeDispatch(d.fx, OpSetChunk, 0, static_cast<intptr_t>(copy.size()), copy.data(), 0, crashed);
	if (crashed)
	{
		failed_ = true;
		err = L"plug-in crashed while restoring ChunkData";
		return false;
	}
	return true;
}

bool Vst2Plugin::GetState(std::vector<uint8_t>& data)
{
	Impl& d = *d_;
	if (!d.fx || !(d.fx->flags & kFlagProgramChunks))
		return false;
	bool crashed = false;
	void* p = nullptr;
	intptr_t n = SafeDispatch(d.fx, OpGetChunk, 0, 0, &p, 0, crashed);
	if (crashed || !p || n <= 0)
		return false;
	data.assign(static_cast<uint8_t*>(p), static_cast<uint8_t*>(p) + n);
	return true;
}

std::vector<std::wstring> Vst2Plugin::ParamNames()
{
	std::vector<std::wstring> out;
	Impl& d = *d_;
	if (!d.fx)
		return out;
	bool crashed = false;
	for (int32_t i = 0; i < d.fx->numParams && !crashed; i++)
	{
		char buf[256] = {};
		SafeDispatch(d.fx, OpGetParamName, i, 0, buf, 0, crashed);
		out.push_back(std::to_wstring(i) + L"\t" + Trimmed(FromAnsi(buf)));
	}
	return out;
}

bool Vst2Plugin::SetParam(const std::wstring& key, double value, std::wstring& err)
{
	Impl& d = *d_;
	if (!d.fx)
		return false;
	bool numeric = !key.empty() && std::all_of(key.begin(), key.end(), [](wchar_t c) { return iswdigit(c); });
	int32_t index = -1;
	if (numeric)
	{
		int k = _wtoi(key.c_str());
		if (k >= 0 && k < d.fx->numParams)
			index = k;
	}
	else
	{
		bool crashed = false;
		for (int32_t i = 0; i < d.fx->numParams && index < 0 && !crashed; i++)
		{
			char buf[256] = {};
			SafeDispatch(d.fx, OpGetParamName, i, 0, buf, 0, crashed);
			if (_wcsicmp(Trimmed(FromAnsi(buf)).c_str(), key.c_str()) == 0)
				index = i;
		}
	}
	if (index < 0)
	{
		err = L"unknown parameter " + key;
		return false;
	}
	d.fx->setParameter(d.fx, index, static_cast<float>((std::min)(1.0, (std::max)(0.0, value))));
	return true;
}

bool Vst2Plugin::Prepare(double fs, int maxFrames, int inCh, int outCh, std::wstring& err)
{
	Impl& d = *d_;
	if (!d.fx || failed_)
		return false;
	if (!(d.fx->flags & kFlagCanReplacing) || !d.fx->processReplacing)
	{
		err = L"VST2 plug-in has no 32-bit replacing process";
		return false;
	}
	d.sampleRate = fs;
	d.maxFrames = maxFrames;
	bool crashed = false;
	SafeDispatch(d.fx, OpSetSampleRate, 0, 0, nullptr, static_cast<float>(fs), crashed);
	SafeDispatch(d.fx, OpSetBlockSize, 0, maxFrames, nullptr, 0, crashed);
	if ((inCh > 0 && inCh != d.fx->numInputs) || (outCh > 0 && outCh != d.fx->numOutputs))
	{
		// 채널 수 바꾸기 부탁 (받는 플러그인만)
		SpeakerArrangement a = {}, b = {};
		int ni = inCh > 0 ? inCh : d.fx->numInputs, no = outCh > 0 ? outCh : d.fx->numOutputs;
		a.type = ni == 1 ? kArrangementMono : ni == 2 ? kArrangementStereo : kArrangementUser;
		a.numChannels = (std::min)(ni, 32);
		b.type = no == 1 ? kArrangementMono : no == 2 ? kArrangementStereo : kArrangementUser;
		b.numChannels = (std::min)(no, 32);
		SafeDispatch(d.fx, OpSetSpeakerArrangement, 0, reinterpret_cast<intptr_t>(&a), &b, 0, crashed);
		if ((inCh > 0 && inCh != d.fx->numInputs) || (outCh > 0 && outCh != d.fx->numOutputs))
		{
			err = L"plug-in does not accept " + std::to_wstring(ni) + L" in / " + std::to_wstring(no) + L" out (it offers " +
				std::to_wstring(d.fx->numInputs) + L" / " + std::to_wstring(d.fx->numOutputs) + L")";
			return false;
		}
	}
	SafeDispatch(d.fx, OpMainsChanged, 0, 1, nullptr, 0, crashed);
	SafeDispatch(d.fx, OpStartProcess, 0, 0, nullptr, 0, crashed);
	d.on = true;
	if (crashed)
	{
		failed_ = true;
		err = L"plug-in crashed while starting";
		return false;
	}
	inCh_ = d.fx->numInputs;
	outCh_ = d.fx->numOutputs;
	latency_ = (std::max)(0, d.fx->initialDelay);
	d.time.sampleRate = fs;
	d.time.tempo = 120;
	d.time.timeSigNumerator = 4;
	d.time.timeSigDenominator = 4;
	d.time.flags = kTimePlaying | kTimeTempoValid | kTimeSigValid | kTimePpqValid;
	return true;
}

void Vst2Plugin::Process(const float* const* in, float* const* out, int frames)
{
	Impl& d = *d_;
	if (failed_ || !d.on || frames > d.maxFrames)
	{
		PassThrough(in, out, frames);
		return;
	}
	t_audio = true;
	bool ok = SafeReplacing(d.fx, const_cast<float**>(in), const_cast<float**>(out), frames);
	t_audio = false;
	if (!ok)
	{
		failed_ = true;
		PassThrough(in, out, frames);
		return;
	}
	d.time.samplePos += frames;
	d.time.ppqPos = d.time.samplePos / d.sampleRate * d.time.tempo / 60.0;
}
bool Vst2Plugin::HasEditor()
{
	return d_->fx && (d_->fx->flags & kFlagHasEditor);
}

namespace
{
struct Rect16
{
	int16_t top, left, bottom, right;
};
}  // namespace

bool Vst2Plugin::OpenEditor(void* parent, int& w, int& h)
{
	Impl& d = *d_;
	if (!HasEditor() || d.editorOpen)
		return false;
	bool crashed = false;
	Rect16* r = nullptr;
	SafeDispatch(d.fx, OpEditGetRect, 0, 0, &r, 0, crashed);   // 일부 플러그인은 연 뒤에야 크기를 앎
	SafeDispatch(d.fx, OpEditOpen, 0, 0, parent, 0, crashed);
	if (crashed)
		return false;
	d.editorOpen = true;
	r = nullptr;
	SafeDispatch(d.fx, OpEditGetRect, 0, 0, &r, 0, crashed);
	if (r)
	{
		w = r->right - r->left;
		h = r->bottom - r->top;
	}
	return true;
}

void Vst2Plugin::CloseEditor()
{
	Impl& d = *d_;
	if (!d.editorOpen)
		return;
	bool crashed = false;
	SafeDispatch(d.fx, OpEditClose, 0, 0, nullptr, 0, crashed);
	d.editorOpen = false;
}

void Vst2Plugin::EditorIdle()
{
	Impl& d = *d_;
	if (d.editorOpen)
	{
		bool crashed = false;
		SafeDispatch(d.fx, OpEditIdle, 0, 0, nullptr, 0, crashed);
	}
}
}  // namespace ddk
