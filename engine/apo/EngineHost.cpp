#include "EngineHost.h"

#include "../core/Text.h"
#include "Shared.h"

#include <sddl.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <limits>
#include <new>
#include <stdexcept>
#include <set>

namespace ddk
{
bool SplitRegistryKey(const std::wstring& name, HKEY& root, std::wstring& sub);   // core/Expr.cpp

EngineHost::EngineHost() : volumeDb_(std::numeric_limits<float>::quiet_NaN())
{
	for (auto& r : retired_)
		r.store(nullptr);
	for (auto& h : loadHist_)
		h.store(0);
	LARGE_INTEGER f;
	QueryPerformanceFrequency(&f);
	qpcToUs_ = 1e6 / static_cast<double>(f.QuadPart);
}

EngineHost::~EngineHost()
{
	Stop();
}

void EngineHost::Start(const Context& ctx, int maxFrames, const std::wstring& configPath)
{
	Stop();
	ctx_ = ctx;
	maxFrames_ = maxFrames;
	configPath_ = configPath;
	fadeLen_ = (std::max)(1, static_cast<int>(ctx.sampleRate * 0.02));   // 20 ms
	scratch_.assign(static_cast<size_t>(maxFrames) * ctx.outputChannels, 0.0f);
	stop_ = CreateEventW(nullptr, TRUE, FALSE, nullptr);
	reloaded_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
	firstReady_ = CreateEventW(nullptr, TRUE, FALSE, nullptr);
	level_.Init(ctx.sampleRate, ctx.outputChannels, maxFrames, kStemMaxDelay);
	OpenMeter();
	thread_ = CreateThread(nullptr, 0, &EngineHost::WatchThread, this, 0, nullptr);
	if (thread_ && WaitForSingleObject(firstReady_, 1500) == WAIT_OBJECT_0)
		current_ = pending_.exchange(nullptr, std::memory_order_acquire);   // 크로스페이드 없이 바로
}

void EngineHost::Stop()
{
	if (thread_)
	{
		SetEvent(stop_);
		WaitForSingleObject(thread_, 10000);
		CloseHandle(thread_);
		thread_ = nullptr;
	}
	if (stop_)
		CloseHandle(stop_), stop_ = nullptr;
	if (reloaded_)
		CloseHandle(reloaded_), reloaded_ = nullptr;
	if (firstReady_)
		CloseHandle(firstReady_), firstReady_ = nullptr;
	CloseMeter();
	delete pending_.exchange(nullptr);
	CollectRetired();
	delete fading_;
	fading_ = nullptr;
	delete current_;
	current_ = nullptr;
	delete stems_.exchange(nullptr);
	stemFrame_ = StemFrame();
}

Engine* EngineHost::BuildEngine(std::vector<std::wstring>& files, std::vector<std::wstring>& regKeys)
{
	// audiodg 안이라 처리 못 한 C++ 예외 하나가 Windows 소리 전체를 멈춤 → 여기서 막고 원음으로.
	// (아주 긴 IR · 큰 파일로 메모리가 모자랄 때 등. VST 고장은 PluginGuard 가 따로 막음)
	std::wstring why;
	try
	{
		return BuildEngineImpl(files, regKeys);
	}
	catch (const std::bad_alloc&)
	{
		why = L"not enough memory to load the configuration (very long convolution IR or large file?)";
	}
	catch (const std::exception& ex)
	{
		const char* w = ex.what();
		why = L"could not load the configuration: " + std::wstring(w, w + strlen(w));
	}
	catch (...)
	{
		why = L"could not load the configuration";
	}
	try
	{
		Program p;
		Diagnostic d;
		d.file = configPath_;
		d.message = why + L" - passing audio through unchanged";
		p.diagnostics.push_back(d);
		auto* e = new Engine();
		e->Build(p, ctx_.sampleRate, maxFrames_);
		if (files.empty())
			files.push_back(configPath_);   // 그대로 지켜보다가 고치면 다시 읽음
		WriteStatus(p, *e);
		return e;
	}
	catch (...)
	{
		return nullptr;   // 이것도 안 되면 엔진 없이 (ProcessInner 가 원음을 그대로 보냄)
	}
}

Engine* EngineHost::BuildEngineImpl(std::vector<std::wstring>& files, std::vector<std::wstring>& regKeys)
{
	Program p = LoadConfig(configPath_, ctx_);
	auto* e = new Engine();
	e->Build(p, ctx_.sampleRate, maxFrames_);
	e->SetVolumeSource(&volumeDb_);
	SetUpVolume(e->UsesVolume());
	e->SetStemSource(&stemFrame_);
	if (e->StemDelayMs() > 0 && !stems_.load(std::memory_order_relaxed))
	{
		auto* link = new StemLink();
		if (link->Open(ctx_.deviceGuid, ctx_.sampleRate, ctx_.outputChannels, maxFrames_))
			stems_.store(link, std::memory_order_release);
		else
			delete link;   // 못 만들면 원음 그대로
	}
	files = p.files;
	regKeys = p.registryKeys;
	if (files.empty())
		files.push_back(configPath_);   // 아직 없는 파일도 폴더는 지켜봄
	WriteStatus(p, *e);
	return e;
}

void EngineHost::SetUpVolume(bool wanted)
{
	wchar_t buf[32];   // 시험용: DDK_VOLUME_DB 로 고정
	const DWORD n = GetEnvironmentVariableW(L"DDK_VOLUME_DB", buf, 32);
	if (n > 0 && n < 32)
	{
		volumeDb_.store(static_cast<float>(_wtof(buf)), std::memory_order_relaxed);
		return;
	}
	if (!wanted)
	{
		volume_.Stop();
		return;
	}
	if (!volumeEvent_)
		volumeEvent_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
	if (!volume_.Active())
		volume_.Start(ctx_.deviceGuid, volumeEvent_);
	ReadVolume();
}

void EngineHost::ReadVolume()
{
	float db;
	if (volume_.Read(db))
		volumeDb_.store(db, std::memory_order_relaxed);
}

std::wstring EngineHost::StatusPath(const wchar_t* suffix) const
{
	std::wstring dir = StatusDir();
	CreateDirectoryW(dir.c_str(), nullptr);
	std::wstring id;
	for (wchar_t c : ctx_.deviceGuid)
		if (iswalnum(c) || c == L'-')
			id += static_cast<wchar_t>(towlower(c));   // 앱의 장치 id 와 맞춤 (소문자)
	if (id.empty())
		id = L"unknown";
	return dir + L"\\" + id + L"_" + ctx_.stage + suffix + L".txt";
}

static void WriteUtf8File(const std::wstring& path, const std::wstring& s)
{
	std::wstring tmp = path + L".tmp";
	std::string utf8 = ToUtf8(s);
	FILE* f = nullptr;
	if (_wfopen_s(&f, tmp.c_str(), L"wb") == 0 && f)
	{
		fwrite(utf8.data(), 1, utf8.size(), f);
		fclose(f);
		MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING);
	}
}

void EngineHost::FlushLoad(bool force)
{
	const ULONGLONG now = GetTickCount64();
	if (!force && now - lastFlush_ < 2000)
		return;
	const double secs0 = lastFlush_ ? (now - lastFlush_) / 1000.0 : -1.0;   // 첫 기록은 시작부터 (블록 수로 셈)
	lastFlush_ = now;
	uint32_t hist[kLoadBins];
	uint64_t n = 0;
	for (int i = 0; i < kLoadBins; i++)
		n += hist[i] = loadHist_[i].exchange(0, std::memory_order_relaxed);
	const uint64_t sumUs = loadSumUs_.exchange(0, std::memory_order_relaxed);
	const uint32_t maxUs = loadMaxUs_.exchange(0, std::memory_order_relaxed);
	const uint32_t periodUs = loadPeriodUs_.load(std::memory_order_relaxed);
	if (n == 0)
		return;   // 소리가 안 남 — 마지막 기록을 그대로 둠 (앱이 시각으로 오래됐는지 봄)
	uint64_t over = 0;
	for (int i = 100; i < kLoadBins; i++)
		over += hist[i];   // 주기 이상 걸린 블록 = 끊길 수 있음
	auto pct = [&](double q) {
		uint64_t want = static_cast<uint64_t>(q * static_cast<double>(n - 1)), acc = 0;
		for (int i = 0; i < kLoadBins; i++)
			if ((acc += hist[i]) > want)
				return i;
		return kLoadBins - 1;
	};
	const double secs = secs0 >= 0 ? secs0 : static_cast<double>(n) * periodUs / 1e6;
	totBlocks_ += n;
	totOver_ += over;
	totMaxUs_ = (std::max)(totMaxUs_, maxUs);
	SYSTEMTIME t;
	GetLocalTime(&t);
	wchar_t buf[640];
	const double avgPct = periodUs ? 100.0 * static_cast<double>(sumUs) / (static_cast<double>(n) * periodUs) : 0;
	swprintf_s(buf,
		L"time=%04u-%02u-%02u %02u:%02u:%02u\nseconds=%.1f\nblocks=%llu\nperiodMs=%.3f\n"
		L"avgPct=%.1f\np50Pct=%d\np99Pct=%d\np999Pct=%d\nmaxMs=%.3f\nover=%llu\n"
		L"totalBlocks=%llu\ntotalOver=%llu\ntotalMaxMs=%.3f\n",
		t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, secs, static_cast<unsigned long long>(n),
		periodUs / 1000.0, avgPct, pct(0.5), pct(0.99), pct(0.999), maxUs / 1000.0, static_cast<unsigned long long>(over),
		static_cast<unsigned long long>(totBlocks_), static_cast<unsigned long long>(totOver_), totMaxUs_ / 1000.0);
	WriteUtf8File(StatusPath(L"_load"), buf);
	loadWritten_ = true;
}

void EngineHost::WriteStatus(const Program& p, const Engine& e)
{
	std::wstring path = StatusPath(L"");
	std::wstring s;
	SYSTEMTIME t;
	GetLocalTime(&t);
	wchar_t when[64];
	swprintf_s(when, L"%04u-%02u-%02u %02u:%02u:%02u", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
	s += L"device=" + ctx_.deviceName + L"\nconnection=" + ctx_.connectionName + L"\nguid=" + ctx_.deviceGuid +
		L"\nstage=" + ctx_.stage + L"\nsampleRate=" + FormatNumber(ctx_.sampleRate) +
		L"\nchannels=" + std::to_wstring(ctx_.outputChannels) + L"\nconfig=" + configPath_ + L"\nloaded=" + when +
		L"\nerrors=" + std::to_wstring(p.errorCount() + static_cast<int>(e.Diagnostics().size())) + L"\n";
	std::vector<Diagnostic> all = p.diagnostics;
	all.insert(all.end(), e.Diagnostics().begin(), e.Diagnostics().end());
	for (auto& d : all)
		s += std::wstring(d.level == Diagnostic::Level::Error ? L"error\t" : L"warning\t") + d.file + L":" +
			std::to_wstring(d.line) + L"\t" + d.message + L"\n";
	for (auto& n : e.Notes())
		s += L"note\t" + n + L"\n";
	WriteUtf8File(path, s);
}

void EngineHost::Retire(Engine* e)
{
	for (auto& slot : retired_)
	{
		Engine* expected = nullptr;
		if (slot.compare_exchange_strong(expected, e))
			return;
	}
	// 자리가 없으면 (감시 스레드가 멈춘 경우) 조용히 남겨 둠 — 오디오 스레드에서 지우지 않음
}

void EngineHost::CollectRetired()
{
	for (auto& slot : retired_)
		delete slot.exchange(nullptr);
}

bool EngineHost::ProcessSilent(float* out, int frames)
{
	if (tailLeft_ <= 0 || (!current_ && !pending_.load(std::memory_order_relaxed)))
	{
		Meter(nullptr, nullptr, frames);   // 조용함 → 미터가 떨어짐
		return false;
	}
	const int ch = ctx_.outputChannels;
	std::fill(out, out + static_cast<size_t>(frames) * ch, 0.0f);
	int left = tailLeft_;
	Process(out, out, frames);
	tailLeft_ = left - frames;
	return true;
}

void EngineHost::OpenMeter()
{
	CloseMeter();
	std::wstring id;
	for (wchar_t c : ctx_.deviceGuid)
		if (iswalnum(c) || c == L'-')
			id += static_cast<wchar_t>(towlower(c));
	if (id.empty())
		id = L"unknown";
	const std::wstring base = L"DDALKKAK_EQ_meter_" + id + L"_" + ctx_.stage;
	// 오디오 서비스(LocalService) 가 만들고, 로그인한 사용자(앱)는 읽기만
	PSECURITY_DESCRIPTOR sd = nullptr;
	SECURITY_ATTRIBUTES sa = {sizeof(sa), nullptr, FALSE};
	if (ConvertStringSecurityDescriptorToSecurityDescriptorW(L"D:(A;;GA;;;SY)(A;;GA;;;LS)(A;;GA;;;BA)(A;;GA;;;OW)(A;;GR;;;AU)",
			SDDL_REVISION_1, &sd, nullptr))
		sa.lpSecurityDescriptor = sd;
	for (const wchar_t* ns : {L"Global\\", L"Local\\"})
	{
		meterMap_ = CreateFileMappingW(INVALID_HANDLE_VALUE, sd ? &sa : nullptr, PAGE_READWRITE, 0, sizeof(MeterShm),
			(std::wstring(ns) + base).c_str());
		if (meterMap_)
			break;
	}
	if (sd)
		LocalFree(sd);
	if (!meterMap_)
		return;
	meter_ = static_cast<MeterShm*>(MapViewOfFile(meterMap_, FILE_MAP_WRITE, 0, 0, sizeof(MeterShm)));
	if (!meter_)
	{
		CloseHandle(meterMap_);
		meterMap_ = nullptr;
		return;
	}
	ZeroMemory(meter_, sizeof(MeterShm));
	meter_->channels = static_cast<uint32_t>((std::min)(ctx_.outputChannels, kMeterChannels));
	meter_->sampleRate = static_cast<uint32_t>(ctx_.sampleRate);
	meter_->version = kMeterVersion;
	meter_->bandCount = kMeterBands;
	spectrum_.Init(ctx_.sampleRate);
	meter_->tick = GetTickCount64();
	MemoryBarrier();
	meter_->magic = kMeterMagic;
	OpenControl(id);
}

void EngineHost::OpenControl(const std::wstring& id)
{
	// 로그인한 사용자(앱)가 크기를 써 줌 → 읽고 쓰기. 높은 무결성에 막히지 않게 보통(ME)으로 표시
	PSECURITY_DESCRIPTOR sd = nullptr;
	SECURITY_ATTRIBUTES sa = {sizeof(sa), nullptr, FALSE};
	if (ConvertStringSecurityDescriptorToSecurityDescriptorW(L"D:(A;;GA;;;SY)(A;;GA;;;LS)(A;;GA;;;BA)(A;;GA;;;OW)(A;;GRGW;;;AU)S:(ML;;NW;;;ME)",
			SDDL_REVISION_1, &sd, nullptr))
		sa.lpSecurityDescriptor = sd;
	for (const wchar_t* ns : {L"Global\\", L"Local\\"})
	{
		ctlMap_ = CreateFileMappingW(INVALID_HANDLE_VALUE, sd ? &sa : nullptr, PAGE_READWRITE, 0, sizeof(CtlShm),
			(std::wstring(ns) + L"DDALKKAK_EQ_ctl_" + id + L"_" + ctx_.stage).c_str());
		if (ctlMap_)
			break;
	}
	if (sd)
		LocalFree(sd);
	if (!ctlMap_)
		return;
	ctl_ = static_cast<CtlShm*>(MapViewOfFile(ctlMap_, FILE_MAP_WRITE, 0, 0, sizeof(CtlShm)));
	if (!ctl_)
	{
		CloseHandle(ctlMap_);
		ctlMap_ = nullptr;
		return;
	}
	ctl_->version = kCtlVersion;   // 앱이 열어 둔 채로 엔진만 다시 켜졌으면 값이 남아 있음 → 그대로 이어 씀
	MemoryBarrier();
	ctl_->magic = kCtlMagic;
}

void EngineHost::CloseMeter()
{
	if (meter_)
	{
		for (int c = 0; c < kMeterChannels; c++)
			meter_->inPeak[c] = meter_->outPeak[c] = 0.0f;
		ZeroMemory(meter_->bands, sizeof(meter_->bands));
		meter_->tick = 0;
		UnmapViewOfFile(meter_);
		meter_ = nullptr;
	}
	if (meterMap_)
		CloseHandle(meterMap_), meterMap_ = nullptr;
	if (ctl_)
		UnmapViewOfFile(ctl_), ctl_ = nullptr;
	if (ctlMap_)
		CloseHandle(ctlMap_), ctlMap_ = nullptr;
}

void EngineHost::Meter(const float* in, const float* out, int frames)
{
	if (!meter_ || frames <= 0 || ctx_.sampleRate <= 0)
		return;
	const int ch = ctx_.outputChannels;
	const int n = (std::min)(ch, kMeterChannels);
	// 떨어지는 속도: 약 12 dB/초 (피크는 바로 올라감)
	const float fall = std::pow(10.0f, -12.0f / 20.0f * static_cast<float>(frames) / static_cast<float>(ctx_.sampleRate));
	float outPk[kMeterChannels] = {};
	if (out)
		for (int i = 0; i < frames; i++)
			for (int c = 0; c < n; c++)
				outPk[c] = (std::max)(outPk[c], std::fabs(out[static_cast<size_t>(i) * ch + c]));
	bool clip = false;
	for (int c = 0; c < n; c++)
	{
		const float pin = in ? inPeak_[c] : 0.0f;
		meter_->inPeak[c] = (std::max)(pin, meter_->inPeak[c] * fall);
		meter_->outPeak[c] = (std::max)(outPk[c], meter_->outPeak[c] * fall);
		clip = clip || outPk[c] > 1.0f;
	}
	if (clip)
		meter_->clips++;
	if (spectrum_.Feed(out, frames, ch, meter_->bands))
		meter_->bandSeq++;
	meter_->tick = GetTickCount64();
}

void EngineHost::Process(const float* in, float* out, int frames)
{
	LARGE_INTEGER a, z;
	if (meter_)
	{
		const int ch = ctx_.outputChannels;
		const int n = (std::min)(ch, kMeterChannels);
		for (int c = 0; c < n; c++)
			inPeak_[c] = 0.0f;
		for (int i = 0; i < frames; i++)
			for (int c = 0; c < n; c++)
				inPeak_[c] = (std::max)(inPeak_[c], std::fabs(in[static_cast<size_t>(i) * ch + c]));
	}
	QueryPerformanceCounter(&a);
	ProcessInner(in, out, frames);
	QueryPerformanceCounter(&z);
	Meter(in, out, frames);
	if (frames <= 0 || ctx_.sampleRate <= 0)
		return;
	const double us = static_cast<double>(z.QuadPart - a.QuadPart) * qpcToUs_;
	const double periodUs = 1e6 * frames / ctx_.sampleRate;
	int bin = static_cast<int>(100.0 * us / periodUs);
	if (bin >= kLoadBins)
		bin = kLoadBins - 1;
	loadHist_[bin < 0 ? 0 : bin].fetch_add(1, std::memory_order_relaxed);
	loadSumUs_.fetch_add(static_cast<uint64_t>(us), std::memory_order_relaxed);
	const uint32_t u = static_cast<uint32_t>(us);
	uint32_t m = loadMaxUs_.load(std::memory_order_relaxed);
	while (u > m && !loadMaxUs_.compare_exchange_weak(m, u, std::memory_order_relaxed))
	{
	}
	loadPeriodUs_.store(static_cast<uint32_t>(periodUs), std::memory_order_relaxed);
}

void EngineHost::ProcessInner(const float* in, float* out, int frames)
{
	const int ch = ctx_.outputChannels;
	StemLink* stems = stems_.load(std::memory_order_acquire);
	if ((stems || level_.Active() || (current_ && current_->LevelMatch())) && frames > maxFrames_)   // 한 번에 maxFrames 까지 → 나눠서
	{
		for (int at = 0; at < frames; at += maxFrames_)
			ProcessInner(in + static_cast<size_t>(at) * ch, out + static_cast<size_t>(at) * ch, (std::min)(maxFrames_, frames - at));
		return;
	}
	tailLeft_ = 0;   // 아래에서 쓰는 엔진 기준으로 다시 잡음 (조용한 블록에서 부르면 ProcessSilent 가 되돌림)
	Engine* next = pending_.exchange(nullptr, std::memory_order_acquire);
	if (next)
	{
		if (fading_ && fadePos_ < 0)   // 준비만 하던 것 → 버리고 들리던 것은 그대로
			Retire(current_);
		else
		{
			if (fading_)
				Retire(fading_);
			fading_ = current_;
		}
		current_ = next;
		fadePos_ = -next->WarmFrames();
	}
	if (!current_)
	{
		if (in != out)
			std::copy(in, in + static_cast<size_t>(frames) * ch, out);
		return;
	}
	const float* raw = in;
	in = MatchLevel(in, frames);
	tailLeft_ = (std::max)(current_->TailFrames(), fading_ ? fading_->TailFrames() : 0) + level_.LookFrames();
	if (stems)
	{
		stems->Step(raw, frames, current_->StemDelayMs(), current_->StemAuto(), stemFrame_, in, &level_);
		if (stems->DelayFrames() > 0)
			tailLeft_ += stems->DelayFrames() + frames;   // 늦춰 둔 소리까지 다 내보냄
	}
	if (fading_ && frames <= maxFrames_)
	{
		// 이전 엔진을 먼저 (제자리 처리라 입력이 덮이기 전에)
		fading_->Process(in, ch, scratch_.data(), ch, frames);
		current_->Process(in, ch, out, ch, frames);
		for (int i = 0; i < frames; i++)
		{
			float t = fadePos_ + i >= fadeLen_ ? 1.0f : fadePos_ + i <= 0 ? 0.0f : static_cast<float>(fadePos_ + i) / static_cast<float>(fadeLen_);
			for (int c = 0; c < ch; c++)
			{
				size_t k = static_cast<size_t>(i) * ch + c;
				out[k] = out[k] * t + scratch_[k] * (1.0f - t);
			}
		}
		fadePos_ += frames;
		if (fadePos_ >= fadeLen_)
		{
			Retire(fading_);
			fading_ = nullptr;
		}
		return;
	}
	if (fading_)   // 블록이 너무 길어 크로스페이드 못 함 → 바로 넘김
	{
		Retire(fading_);
		fading_ = nullptr;
	}
	current_->Process(in, ch, out, ch, frames);
}

const float* EngineHost::MatchLevel(const float* in, int frames)
{
	if (frames > maxFrames_)
		return in;
	const bool alive = ctl_ && ctl_->tick && GetTickCount64() - ctl_->tick < kCtlStaleMs;
	in = level_.Run(in, frames, current_->LevelMatch(), alive ? ctl_ : nullptr, meter_);
	if (meter_)
		meter_->levelGain = static_cast<float>(level_.Db());
	return in;
}

bool EngineHost::WaitForReload(DWORD timeoutMs)
{
	return reloaded_ && WaitForSingleObject(reloaded_, timeoutMs) == WAIT_OBJECT_0;
}

DWORD WINAPI EngineHost::WatchThread(LPVOID self)
{
	static_cast<EngineHost*>(self)->Watch();
	return 0;
}

void EngineHost::Watch()
{
	// 플러그인(VST3)이 COM·창 메시지를 쓸 수 있게: STA + 메시지 펌프
	HRESULT co = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
	std::vector<std::wstring> files, regKeys;
	{
		Engine* first = BuildEngine(files, regKeys);
		delete pending_.exchange(first, std::memory_order_release);
		SetEvent(firstReady_);
	}
	while (true)
	{
		std::set<std::wstring> dirs;
		for (auto& f : files)
			dirs.insert(Lower(DirOf(f)));
		std::vector<HANDLE> handles = {stop_};
		const bool withVolume = volume_.Active() && volumeEvent_;
		if (withVolume)
			handles.push_back(volumeEvent_);   // 1번 자리 (바뀌면 값만 읽고 계속 기다림)
		const size_t firstFile = handles.size();
		std::vector<std::wstring> missing;   // 아직 없는 폴더 (생기면 다시 읽음)
		for (auto& d : dirs)
		{
			if (handles.size() >= MAXIMUM_WAIT_OBJECTS)
				break;
			HANDLE h = FindFirstChangeNotificationW(d.c_str(), FALSE,
				FILE_NOTIFY_CHANGE_LAST_WRITE | FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_SIZE);
			if (h != INVALID_HANDLE_VALUE)
				handles.push_back(h);
			else
				missing.push_back(d);
		}
		// readRegString / readRegDWORD 로 읽은 키: 값이 바뀌면 다시 읽음 (없는 키는 생기는지 1초마다 봄)
		std::set<std::wstring> keys;
		for (auto& k : regKeys)
			keys.insert(Lower(k));
		std::vector<HKEY> openKeys;
		std::vector<std::pair<HKEY, std::wstring>> missingKeys;
		for (auto& k : keys)
		{
			HKEY root;
			std::wstring sub;
			if (!SplitRegistryKey(k, root, sub))
				continue;
			HKEY h = nullptr;
			if (RegOpenKeyExW(root, sub.c_str(), 0, KEY_NOTIFY, &h) != ERROR_SUCCESS)
			{
				missingKeys.push_back({root, sub});
				continue;
			}
			if (handles.size() >= MAXIMUM_WAIT_OBJECTS)
			{
				RegCloseKey(h);
				break;
			}
			HANDLE ev = CreateEventW(nullptr, TRUE, FALSE, nullptr);
			if (ev && RegNotifyChangeKeyValue(h, FALSE, REG_NOTIFY_CHANGE_NAME | REG_NOTIFY_CHANGE_LAST_SET, ev, TRUE) ==
					ERROR_SUCCESS)
			{
				handles.push_back(ev);
				openKeys.push_back(h);
			}
			else
			{
				if (ev)
					CloseHandle(ev);
				RegCloseKey(h);
			}
		}
		const size_t fileHandles = handles.size() - openKeys.size();
		const bool missingDir = !missing.empty() || !missingKeys.empty();
		DWORD r;
		// 플러그인의 타이머 메시지 · 볼륨 알림이 계속 와도 제때 깨어나게 (안 그러면 부하 기록 · 치우기가 밀림)
		ULONGLONG until = GetTickCount64() + (missingDir ? 1000 : 2000);
		while (true)
		{
			const ULONGLONG now = GetTickCount64();
			r = MsgWaitForMultipleObjects(static_cast<DWORD>(handles.size()), handles.data(), FALSE,
				now < until ? static_cast<DWORD>(until - now) : 0, QS_ALLINPUT);
			if (withVolume && r == WAIT_OBJECT_0 + 1)
			{
				ReadVolume();
				if (GetTickCount64() < until)
					continue;
				r = WAIT_TIMEOUT;
			}
			if (r == WAIT_OBJECT_0 + handles.size())
			{
				MSG msg;
				while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE))
				{
					TranslateMessage(&msg);
					DispatchMessageW(&msg);
				}
				if (GetTickCount64() < until)
					continue;
				r = WAIT_TIMEOUT;
			}
			if (withVolume && r == WAIT_TIMEOUT)
				ReadVolume();   // 알림을 놓친 경우
			if (r != WAIT_TIMEOUT || missingDir)
				break;
			CollectRetired();   // 파일 감시는 열어 둔 채로 (닫았다 열면 그 사이 바뀐 것을 놓칠 수 있음)
			FlushLoad(false);
			until = GetTickCount64() + 2000;
		}
		for (size_t i = firstFile; i < handles.size(); i++)
		{
			if (i < fileHandles)
				FindCloseChangeNotification(handles[i]);
			else
				CloseHandle(handles[i]);
		}
		for (HKEY h : openKeys)
			RegCloseKey(h);
		CollectRetired();
		FlushLoad(r == WAIT_OBJECT_0);
		if (r == WAIT_OBJECT_0)
			break;
		bool changed = r > WAIT_OBJECT_0 && r < WAIT_OBJECT_0 + handles.size();
		if (!changed && missingDir)
		{
			// 설정 폴더가 생겼는지
			bool appeared = false;
			for (auto& d : missing)
				if (GetFileAttributesW(d.c_str()) != INVALID_FILE_ATTRIBUTES)
					appeared = true;
			for (auto& mk : missingKeys)
			{
				HKEY h = nullptr;
				if (RegOpenKeyExW(mk.first, mk.second.c_str(), 0, KEY_NOTIFY, &h) == ERROR_SUCCESS)
				{
					RegCloseKey(h);
					appeared = true;
				}
			}
			changed = appeared;
		}
		if (!changed)
			continue;
		// 편집기가 여러 번 나눠 쓰는 것을 한 번으로 (100 ms 조용해질 때까지)
		if (WaitForSingleObject(stop_, 100) == WAIT_OBJECT_0)
			break;
		Engine* e = BuildEngine(files, regKeys);
		delete pending_.exchange(e, std::memory_order_release);   // 아직 안 가져간 이전 것은 버림
		reloads_++;
		SetEvent(reloaded_);
	}
	volume_.Stop();
	if (volumeEvent_)
		CloseHandle(volumeEvent_), volumeEvent_ = nullptr;
	if (SUCCEEDED(co))
		CoUninitialize();
}
}  // namespace ddk
