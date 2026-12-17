// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 DDALKKAK EQ contributors
// This program is free software: you can redistribute it and/or modify it under the terms of the GNU General Public
// License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later
// version. See COPYING.
#include "DdkAsio.h"

#include "../apo/AsioReg.h"
#include "../apo/EngineHost.h"
#include "../apo/Shared.h"
#include "../core/Text.h"

#include <xmmintrin.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstring>
#include <memory>
#include <new>
#include <thread>
#include <vector>

static std::atomic<long> g_objects{0}, g_locks{0};

namespace ddk
{
namespace
{
// ---------- 샘플 형식 ----------
int SampleBytes(ASIOSampleType t)   // 0 = 처리 안 하는 형식 (DSD · big-endian) → 통과
{
	switch (t)
	{
	case ASIOSTInt16LSB: return 2;
	case ASIOSTInt24LSB: return 3;
	case ASIOSTInt32LSB:
	case ASIOSTFloat32LSB:
	case ASIOSTInt32LSB16:
	case ASIOSTInt32LSB18:
	case ASIOSTInt32LSB20:
	case ASIOSTInt32LSB24: return 4;
	case ASIOSTFloat64LSB: return 8;
	default: return 0;
	}
}

int IntBits(ASIOSampleType t)
{
	switch (t)
	{
	case ASIOSTInt16LSB:
	case ASIOSTInt32LSB16: return 16;
	case ASIOSTInt32LSB18: return 18;
	case ASIOSTInt32LSB20: return 20;
	case ASIOSTInt24LSB:
	case ASIOSTInt32LSB24: return 24;
	default: return 32;
	}
}

void ToFloat(ASIOSampleType t, const uint8_t* p, float* out, int stride, int n)
{
	const double k = 1.0 / std::ldexp(1.0, IntBits(t) - 1);
	switch (t)
	{
	case ASIOSTInt16LSB:
		for (int i = 0; i < n; i++)
			out[i * stride] = static_cast<float>(reinterpret_cast<const int16_t*>(p)[i] * k);
		break;
	case ASIOSTInt24LSB:
		for (int i = 0; i < n; i++)
		{
			const uint8_t* b = p + i * 3;
			const int32_t v = static_cast<int32_t>((b[0] << 8) | (b[1] << 16) | (static_cast<uint32_t>(b[2]) << 24)) >> 8;
			out[i * stride] = static_cast<float>(v * k);
		}
		break;
	case ASIOSTFloat32LSB:
		for (int i = 0; i < n; i++)
			out[i * stride] = reinterpret_cast<const float*>(p)[i];
		break;
	case ASIOSTFloat64LSB:
		for (int i = 0; i < n; i++)
			out[i * stride] = static_cast<float>(reinterpret_cast<const double*>(p)[i]);
		break;
	default:
		for (int i = 0; i < n; i++)
			out[i * stride] = static_cast<float>(reinterpret_cast<const int32_t*>(p)[i] * k);
	}
}

void FromFloat(ASIOSampleType t, const float* in, int stride, uint8_t* p, int n)
{
	if (t == ASIOSTFloat32LSB)
	{
		for (int i = 0; i < n; i++)
			reinterpret_cast<float*>(p)[i] = in[i * stride];
		return;
	}
	if (t == ASIOSTFloat64LSB)
	{
		for (int i = 0; i < n; i++)
			reinterpret_cast<double*>(p)[i] = in[i * stride];
		return;
	}
	const double full = std::ldexp(1.0, IntBits(t) - 1), hi = full - 1;
	for (int i = 0; i < n; i++)
	{
		const double x = in[i * stride] * full;
		const int32_t v = static_cast<int32_t>((std::min)(hi, (std::max)(-full, std::floor(x + 0.5))));
		if (t == ASIOSTInt16LSB)
			reinterpret_cast<int16_t*>(p)[i] = static_cast<int16_t>(v);
		else if (t == ASIOSTInt24LSB)
		{
			p[i * 3] = static_cast<uint8_t>(v);
			p[i * 3 + 1] = static_cast<uint8_t>(v >> 8);
			p[i * 3 + 2] = static_cast<uint8_t>(v >> 16);
		}
		else
			reinterpret_cast<int32_t*>(p)[i] = v;
	}
}

// ---------- 감싼 드라이버 ----------
class Wrapper;
constexpr int kSlots = 4;   // ASIO 콜백에는 '누구 것인지'가 없어서 자리마다 함수를 따로 둠
std::atomic<Wrapper*> g_slot[kSlots];

class Wrapper final : public IASIO
{
public:
	Wrapper(IASIO* real, const CLSID& target, const std::wstring& id, const std::wstring& name)
		: real_(real), target_(target), id_(id), name_(name)
	{
		CLSIDFromString(id.c_str(), &self_);
		g_objects++;
	}
	~Wrapper()
	{
		if (slot_ >= 0)
		{
			if (real_)
				real_->stop(), real_->disposeBuffers();
			Forget();
		}
		if (real_)
			real_->Release();
		g_objects--;
	}

	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		if (!ppv)
			return E_POINTER;
		if (iid == __uuidof(IUnknown) || iid == self_)   // ASIO 는 CLSID 를 인터페이스 id 로도 씀
		{
			*ppv = static_cast<IASIO*>(this);
			AddRef();
			return S_OK;
		}
		*ppv = nullptr;
		return E_NOINTERFACE;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return static_cast<ULONG>(InterlockedIncrement(&ref_)); }
	STDMETHODIMP_(ULONG) Release() override
	{
		const LONG r = InterlockedDecrement(&ref_);
		if (r == 0)
			delete this;
		return static_cast<ULONG>(r);
	}

	ASIOBool init(void* h) override
	{
		if (!real_ && (FAILED(CoCreateInstance(target_, nullptr, CLSCTX_INPROC_SERVER, target_, reinterpret_cast<void**>(&real_))) || !real_))
		{
			real_ = nullptr;
			return ASIOFalse;
		}
		return real_->init(h);
	}
	void getDriverName(char* s) override { strncpy_s(s, kASIODriverNameLength, ToUtf8(L"DDALKKAK EQ: " + name_).c_str(), _TRUNCATE); }
	ASIOInt32 getDriverVersion() override { return real_ ? real_->getDriverVersion() : 1; }
	void getErrorMessage(char* s) override
	{
		if (real_)
			real_->getErrorMessage(s);
		else
			strncpy_s(s, kASIOErrorMessageLength, "DDALKKAK EQ: the original ASIO driver could not be opened", _TRUNCATE);
	}
	ASIOError start() override
	{
		if (!real_)
			return ASE_NotPresent;
		todo_ = 0;
		missed_ = 0;
		usesReady_ = false;
		return real_->start();
	}
	ASIOError stop() override
	{
		const ASIOError r = real_ ? real_->stop() : ASE_NotPresent;
		todo_ = 0;
		return r;
	}
	ASIOError getChannels(ASIOInt32* i, ASIOInt32* o) override { return real_ ? real_->getChannels(i, o) : ASE_NotPresent; }
	ASIOError getLatencies(ASIOInt32* i, ASIOInt32* o) override { return real_ ? real_->getLatencies(i, o) : ASE_NotPresent; }
	ASIOError getBufferSize(ASIOInt32* a, ASIOInt32* b, ASIOInt32* c, ASIOInt32* d) override
	{
		return real_ ? real_->getBufferSize(a, b, c, d) : ASE_NotPresent;
	}
	ASIOError canSampleRate(ASIOSampleRate r) override { return real_ ? real_->canSampleRate(r) : ASE_NotPresent; }
	ASIOError getSampleRate(ASIOSampleRate* r) override { return real_ ? real_->getSampleRate(r) : ASE_NotPresent; }
	ASIOError setSampleRate(ASIOSampleRate r) override
	{
		if (!real_)
			return ASE_NotPresent;
		const ASIOError e = real_->setSampleRate(r);
		if (e == ASE_OK && slot_ >= 0)
		{
			JoinWorker();
			Restart(CurrentRate(r));
		}
		return e;
	}
	ASIOError getClockSources(ASIOClockSource* c, ASIOInt32* n) override { return real_ ? real_->getClockSources(c, n) : ASE_NotPresent; }
	ASIOError setClockSource(ASIOInt32 r) override { return real_ ? real_->setClockSource(r) : ASE_NotPresent; }
	ASIOError getSamplePosition(ASIOSamples* s, ASIOTimeStamp* t) override { return real_ ? real_->getSamplePosition(s, t) : ASE_NotPresent; }
	ASIOError getChannelInfo(ASIOChannelInfo* i) override { return real_ ? real_->getChannelInfo(i) : ASE_NotPresent; }

	ASIOError createBuffers(ASIOBufferInfo* infos, ASIOInt32 n, ASIOInt32 size, ASIOCallbacks* cb) override;
	ASIOError disposeBuffers() override
	{
		if (!real_)
			return ASE_NotPresent;
		const ASIOError r = real_->disposeBuffers();
		Forget();
		return r;
	}
	ASIOError controlPanel() override { return real_ ? real_->controlPanel() : ASE_NotPresent; }
	ASIOError future(ASIOInt32 s, void* p) override { return real_ ? real_->future(s, p) : ASE_NotPresent; }
	ASIOError outputReady() override
	{
		if (!real_)
			return ASE_NotPresent;
		const int t = todo_.load();
		if (t)
			Finish(t - 1);
		const ASIOError r = real_->outputReady();
		if (t && r == ASE_OK)   // 이 프로그램은 다 쓰면 알려 줌 → 콜백이 먼저 끝나도 알릴 때까지 기다림
			usesReady_ = true;
		return r;
	}

	// ---- 드라이버가 부르는 콜백 ----
	void Before(long idx)
	{
		if (todo_.exchange(static_cast<int>(idx) + 1) && usesReady_ && ++missed_ >= 2)
			usesReady_ = false;   // 알려 주다 말면 다시 콜백 끝에서 처리
	}
	void After(long idx)
	{
		if (!usesReady_)
			Finish(static_cast<int>(idx));
	}
	void OnSwitch(long idx, ASIOBool direct)
	{
		Before(idx);
		cb_.bufferSwitch(idx, direct);
		After(idx);
	}
	ASIOTime* OnSwitchTime(ASIOTime* t, long idx, ASIOBool direct)
	{
		Before(idx);
		ASIOTime* r = nullptr;
		if (cb_.bufferSwitchTimeInfo)
			r = cb_.bufferSwitchTimeInfo(t, idx, direct);
		else
			cb_.bufferSwitch(idx, direct);
		After(idx);
		return r;
	}
	void OnRate(ASIOSampleRate r)
	{
		if (cb_.sampleRateDidChange)
			cb_.sampleRateDidChange(r);
		if (slot_ < 0 || r <= 0 || r == rate_.load())
			return;
		paused_ = true;   // 새 샘플레이트로 엔진을 다시 만드는 동안 조용히 (드라이버 스레드는 안 막음)
		JoinWorker();
		worker_ = std::thread([this, r] { Restart(r); });
	}
	ASIOInt32 OnMessage(ASIOInt32 s, ASIOInt32 v, void* m, double* o)
	{
		if (s == kAsioSupportsTimeInfo && !cb_.bufferSwitchTimeInfo)
			return 0;
		return cb_.asioMessage ? cb_.asioMessage(s, v, m, o) : 0;
	}

private:
	struct Channel
	{
		ASIOInt32 num = 0;
		ASIOSampleType type = 0;
		int bytes = 0;
		uint8_t* dev[2] = {};
		std::vector<uint8_t> own[2];
	};

	double CurrentRate(double fallback)
	{
		ASIOSampleRate r = 0;
		return real_->getSampleRate(&r) == ASE_OK && r > 0 ? r : fallback;
	}
	void JoinWorker()
	{
		if (worker_.joinable())
			worker_.join();
	}
	void Restart(double rate)
	{
		paused_ = true;
		AcquireSRWLockExclusive(&lock_);
		if (rate != rate_.load())
			StartHost(rate);
		ReleaseSRWLockExclusive(&lock_);
		paused_ = false;
	}
	void StartHost(double rate)
	{
		const int n = static_cast<int>(ch_.size());
		Context c;
		c.deviceName = name_;
		c.connectionName = L"ASIO";
		c.deviceGuid = id_;
		c.inputChannels = c.outputChannels = n;
		c.channelMask = n == 2 ? 0x3 : n == 6 ? 0x60F : n == 8 ? 0x63F : 0;
		c.sampleRate = rate;
		rate_ = rate;
		host_.reset();   // 미터 공유 메모리를 이어 쓰게 먼저 닫음
		host_ = std::make_unique<EngineHost>();
		host_->Start(c, frames_, ConfigPath());
	}
	void Forget()
	{
		JoinWorker();
		if (slot_ >= 0)
			g_slot[slot_] = nullptr;
		slot_ = -1;
		host_.reset();
		ch_.clear();
		todo_ = 0;
	}
	void Finish(int idx)
	{
		int want = idx + 1;
		if (todo_.compare_exchange_strong(want, 0))
			Render(idx);
	}
	void Render(int idx);

	LONG ref_ = 1;
	IASIO* real_ = nullptr;
	CLSID target_{}, self_{};
	std::wstring id_, name_;
	ASIOCallbacks cb_{};      // 재생 프로그램 것
	ASIOCallbacks ours_{};    // 원래 드라이버에 준 것
	int slot_ = -1;
	int frames_ = 0;
	std::vector<Channel> ch_;   // 출력 (번호 순서 = L R …)
	std::vector<float> io_;
	std::unique_ptr<EngineHost> host_;
	std::atomic<double> rate_{0};
	std::atomic<int> todo_{0};          // 아직 처리 안 한 버퍼 (번호 + 1)
	std::atomic<bool> usesReady_{false};
	std::atomic<bool> paused_{false};
	int missed_ = 0;
	SRWLOCK lock_ = SRWLOCK_INIT;
	std::thread worker_;
};

template <int N>
struct Slot
{
	static void Switch(ASIOInt32 i, ASIOBool d)
	{
		if (Wrapper* w = g_slot[N].load())
			w->OnSwitch(i, d);
	}
	static void Rate(ASIOSampleRate r)
	{
		if (Wrapper* w = g_slot[N].load())
			w->OnRate(r);
	}
	static ASIOInt32 Message(ASIOInt32 s, ASIOInt32 v, void* m, double* o)
	{
		Wrapper* w = g_slot[N].load();
		return w ? w->OnMessage(s, v, m, o) : 0;
	}
	static ASIOTime* Time(ASIOTime* t, ASIOInt32 i, ASIOBool d)
	{
		Wrapper* w = g_slot[N].load();
		return w ? w->OnSwitchTime(t, i, d) : nullptr;
	}
	static void Fill(ASIOCallbacks& c)
	{
		c.bufferSwitch = &Switch;
		c.sampleRateDidChange = &Rate;
		c.asioMessage = &Message;
		c.bufferSwitchTimeInfo = &Time;
	}
};

ASIOError Wrapper::createBuffers(ASIOBufferInfo* infos, ASIOInt32 n, ASIOInt32 size, ASIOCallbacks* cb)
{
	if (!real_)
		return ASE_NotPresent;
	if (!infos || !cb || !cb->bufferSwitch || n < 1 || size < 1)
		return ASE_InvalidParameter;
	if (slot_ >= 0)
		return ASE_InvalidMode;
	for (int i = 0; i < kSlots && slot_ < 0; i++)
	{
		Wrapper* none = nullptr;
		if (g_slot[i].compare_exchange_strong(none, this))
			slot_ = i;
	}
	if (slot_ < 0)
		return ASE_NoMemory;
	cb_ = *cb;
	switch (slot_)
	{
	case 0: Slot<0>::Fill(ours_); break;
	case 1: Slot<1>::Fill(ours_); break;
	case 2: Slot<2>::Fill(ours_); break;
	default: Slot<3>::Fill(ours_); break;
	}
	const ASIOError e = real_->createBuffers(infos, n, size, &ours_);
	if (e != ASE_OK)
	{
		Forget();
		return e;
	}
	frames_ = size;
	std::vector<ASIOBufferInfo*> outs;
	bool known = true;
	for (ASIOInt32 i = 0; i < n; i++)
		if (!infos[i].isInput)
			outs.push_back(&infos[i]);
	std::sort(outs.begin(), outs.end(), [](auto* a, auto* b) { return a->channelNum < b->channelNum; });
	for (ASIOBufferInfo* b : outs)
	{
		ASIOChannelInfo ci{};
		ci.channel = b->channelNum;
		ci.isInput = ASIOFalse;
		Channel c;
		c.num = b->channelNum;
		if (real_->getChannelInfo(&ci) == ASE_OK)
			c.type = ci.type;
		c.bytes = SampleBytes(c.type);
		known = known && c.bytes > 0 && b->buffers[0] && b->buffers[1];
		ch_.push_back(std::move(c));
	}
	if (!known || ch_.empty())   // DSD 등: 버퍼를 안 바꿔치기 → 원래 드라이버와 똑같이
	{
		ch_.clear();
		return e;
	}
	for (size_t k = 0; k < outs.size(); k++)
		for (int j = 0; j < 2; j++)
		{
			ch_[k].dev[j] = static_cast<uint8_t*>(outs[k]->buffers[j]);
			ch_[k].own[j].assign(static_cast<size_t>(size) * ch_[k].bytes, 0);
			outs[k]->buffers[j] = ch_[k].own[j].data();
		}
	io_.assign(static_cast<size_t>(size) * ch_.size(), 0.0f);
	StartHost(CurrentRate(48000));
	return e;
}

void Wrapper::Render(int idx)
{
	if (ch_.empty() || idx < 0 || idx > 1)
		return;
	const bool ok = !paused_ && TryAcquireSRWLockExclusive(&lock_);
	if (!ok)
	{
		for (Channel& c : ch_)
			std::memset(c.dev[idx], 0, static_cast<size_t>(frames_) * c.bytes);
		return;
	}
	const unsigned csr = _mm_getcsr();
	_mm_setcsr(csr | 0x8040);   // 아주 작은 수는 0 으로 (느려지지 않게)
	const int n = static_cast<int>(ch_.size());
	const bool raw = host_->Transparent();
	for (int k = 0; k < n; k++)
		ToFloat(ch_[k].type, ch_[k].own[idx].data(), io_.data() + k, n, frames_);
	host_->Process(io_.data(), io_.data(), frames_);   // raw 여도 미터 · 설정 바꾸기는 돎
	for (int k = 0; k < n; k++)
	{
		if (raw)
			std::memcpy(ch_[k].dev[idx], ch_[k].own[idx].data(), ch_[k].own[idx].size());
		else
			FromFloat(ch_[k].type, io_.data() + k, n, ch_[k].dev[idx], frames_);
	}
	_mm_setcsr(csr);
	ReleaseSRWLockExclusive(&lock_);
}

class Factory final : public IClassFactory
{
public:
	Factory(const CLSID& target, const std::wstring& id, const std::wstring& name) : target_(target), id_(id), name_(name) { g_objects++; }
	~Factory() { g_objects--; }
	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		if (iid == __uuidof(IUnknown) || iid == __uuidof(IClassFactory))
		{
			*ppv = static_cast<IClassFactory*>(this);
			AddRef();
			return S_OK;
		}
		*ppv = nullptr;
		return E_NOINTERFACE;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return static_cast<ULONG>(InterlockedIncrement(&ref_)); }
	STDMETHODIMP_(ULONG) Release() override
	{
		const LONG r = InterlockedDecrement(&ref_);
		if (r == 0)
			delete this;
		return static_cast<ULONG>(r);
	}
	STDMETHODIMP CreateInstance(IUnknown* outer, REFIID iid, void** ppv) override
	{
		if (!ppv)
			return E_POINTER;
		*ppv = nullptr;
		if (outer)
			return CLASS_E_NOAGGREGATION;
		IASIO* a = WrapAsio(nullptr, target_, id_, name_);
		if (!a)
			return E_OUTOFMEMORY;
		const HRESULT hr = a->QueryInterface(iid, ppv);
		a->Release();
		return hr;
	}
	STDMETHODIMP LockServer(BOOL on) override
	{
		g_locks += on ? 1 : -1;
		return S_OK;
	}

private:
	LONG ref_ = 1;
	CLSID target_;
	std::wstring id_, name_;
};
}  // namespace

IASIO* WrapAsio(IASIO* real, const CLSID& target, const std::wstring& id, const std::wstring& name)
{
	return new (std::nothrow) Wrapper(real, target, id, name);
}
}  // namespace ddk

STDAPI DllGetClassObject(REFCLSID clsid, REFIID iid, void** ppv)
{
	if (!ppv)
		return E_POINTER;
	*ppv = nullptr;
	wchar_t id[64];
	StringFromGUID2(clsid, id, 64);
	const std::wstring key = std::wstring(ddk::kAsioOurs) + L"\\" + id;
	CLSID target;
	if (FAILED(CLSIDFromString(ddk::RegText(HKEY_LOCAL_MACHINE, key, L"Target").c_str(), &target)) || target == clsid)
		return CLASS_E_CLASSNOTAVAILABLE;
	auto* f = new (std::nothrow) ddk::Factory(target, id, ddk::RegText(HKEY_LOCAL_MACHINE, key, L"Name"));
	if (!f)
		return E_OUTOFMEMORY;
	const HRESULT hr = f->QueryInterface(iid, ppv);
	f->Release();
	return hr;
}

STDAPI DllCanUnloadNow()
{
	return g_objects == 0 && g_locks == 0 ? S_OK : S_FALSE;
}
