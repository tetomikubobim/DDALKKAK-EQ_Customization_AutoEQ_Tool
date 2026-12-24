#include "StemLink.h"

#include <sddl.h>

#include <algorithm>
#include <cmath>

namespace ddk
{
namespace
{
std::atomic<uint32_t> g_serial{0};
const uint64_t kOwnerStale = 2000, kHelperStale = 3000;   // ms
const float kQuiet = 0.001f;   // -60 dBFS

bool Older(uint64_t now, uint64_t tick, uint64_t ms)
{
	return now > tick && now - tick > ms;
}
}  // namespace

bool StemLink::Open(const std::wstring& deviceGuid, double sampleRate, int channels, int maxFrames)
{
	Close();
	if (sampleRate < 8000 || sampleRate > 192000 || channels < 1 || maxFrames < 1)
		return false;
	std::wstring id;
	for (wchar_t c : deviceGuid)
		if (iswalnum(c) || c == L'-')
			id += static_cast<wchar_t>(towlower(c));
	if (id.empty())
		id = L"unknown";
	// DdkStem 은 로그인한 사용자 권한으로 돎 → 읽고 쓰기. 오디오 서비스의 높은 무결성에 막히지 않게 보통(ME)으로 표시
	PSECURITY_DESCRIPTOR sd = nullptr;
	SECURITY_ATTRIBUTES sa = {sizeof(sa), nullptr, FALSE};
	if (ConvertStringSecurityDescriptorToSecurityDescriptorW(L"D:(A;;GA;;;SY)(A;;GA;;;LS)(A;;GA;;;BA)(A;;GA;;;OW)(A;;GRGW;;;AU)S:(ML;;NW;;;ME)",
			SDDL_REVISION_1, &sd, nullptr))
		sa.lpSecurityDescriptor = sd;
	for (const wchar_t* ns : {L"Global\\", L"Local\\"})
	{
		map_ = CreateFileMappingW(INVALID_HANDLE_VALUE, sd ? &sa : nullptr, PAGE_READWRITE, 0, sizeof(StemShm),
			(std::wstring(ns) + L"DDALKKAK_EQ_stem_" + id).c_str());
		if (map_)
			break;
	}
	if (sd)
		LocalFree(sd);
	if (!map_)
		return false;
	shm_ = static_cast<StemShm*>(MapViewOfFile(map_, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, sizeof(StemShm)));
	if (!shm_)
	{
		Close();
		return false;
	}
	if (shm_->magic.load() != kStemMagic)   // 새로 만듦 (0 으로 채워져 있음)
	{
		shm_->version = kStemVersion;
		shm_->magic.store(kStemMagic);
	}
	else if (shm_->version != kStemVersion)
	{
		Close();
		return false;
	}
	me_ = (static_cast<uint64_t>(GetCurrentProcessId()) << 32) | ++g_serial;
	fs_ = sampleRate;
	ch_ = channels;
	maxFrames_ = maxFrames;
	fade_ = (std::max)(1, static_cast<int>(sampleRate * 0.02));
	stemFade_ = (std::max)(1, static_cast<int>(sampleRate * 0.01));
	cap_ = static_cast<size_t>(StemMaxFrames(sampleRate)) + static_cast<size_t>(maxFrames) + 16;
	line_.assign(cap_ * static_cast<size_t>(channels), 0.0f);
	dry_.assign(static_cast<size_t>(maxFrames) * channels, 0.0f);
	for (auto& s : stems_)
		s.assign(static_cast<size_t>(maxFrames), 0.0f);
	pos_ = 0;
	mix_ = stemGain_ = 0;
	hush_ = 1;
	quietIn_ = quietOut_ = 0;
	return true;
}

void StemLink::Close()
{
	if (shm_)
	{
		uint64_t mine = me_;
		if (me_ && shm_->owner.compare_exchange_strong(mine, 0))
		{
			shm_->active.store(0);
			shm_->wanted.store(0);
		}
		UnmapViewOfFile(shm_);
		shm_ = nullptr;
	}
	if (map_)
		CloseHandle(map_), map_ = nullptr;
}

void StemLink::Step(const float* in, int frames, double delayMs, bool gentle, StemFrame& out, const float* through, const LevelStage* level)
{
	out.dry = nullptr;
	if (!shm_ || frames <= 0 || frames > maxFrames_)
		return;
	const uint64_t now = GetTickCount64();
	uint64_t who = shm_->owner.load(std::memory_order_acquire);
	if (who != me_)
	{
		mix_ = 0;
		if (who != 0 && !Older(now, shm_->ownerTick.load(std::memory_order_relaxed), kOwnerStale))
			return;   // 같은 장치의 다른 엔진이 쓰는 중
		shm_->ownerTick.store(now);
		if (!shm_->owner.compare_exchange_strong(who, me_))
			return;
		pos_ = 0;
		stemGain_ = 0;
		shm_->sampleRate.store(static_cast<uint32_t>(fs_ + 0.5));
		shm_->writePos.store(0);
		gen_ = shm_->gen.fetch_add(1) + 1;
	}
	shm_->ownerTick.store(now, std::memory_order_relaxed);
	uint32_t want = delayMs > 0
		? static_cast<uint32_t>((std::min)(delayMs / 1000.0 * fs_, static_cast<double>(StemMaxFrames(fs_)))) : 0;
	shm_->wanted.store(want ? 1u : 0u, std::memory_order_relaxed);
	if (gentle && mix_ == 1 && want && want != delay_ && (std::max)(want, delay_) <= 2.2 * fs_)   // 노래방의 긴 지연은 켜고 끌 때 바로
	{
		const bool longer = want > delay_;
		if (longer ? quietOut_ >= static_cast<uint64_t>(fs_ * 0.06) : quietIn_ >= delay_)
		{
			start_ = longer && pos_ > delay_ ? pos_ - delay_ : pos_;   // 다음에 나갈 자리부터 새 길이로 (그때까지 쉼)
			delay_ = want;
			gated_ = true;
			stemGain_ = 0;
		}
		else
			want = delay_;
	}
	if (want)
		shm_->delayFrames.store(want, std::memory_order_relaxed);

	// 넘기기
	const uint32_t mask = kStemRing - 1;
	for (int i = 0; i < frames; i++)
	{
		const float* x = in + static_cast<size_t>(i) * ch_;
		const uint32_t k = static_cast<uint32_t>(pos_ + i) & mask;
		shm_->in[0][k] = x[0];
		shm_->in[1][k] = ch_ > 1 ? x[1] : x[0];
		float top = 0;
		for (int c = 0; c < ch_; c++)
			top = (std::max)(top, std::fabs(x[c]));
		quietIn_ = top < kQuiet ? quietIn_ + 1 : 0;
		std::copy(x, x + ch_, line_.begin() + static_cast<std::ptrdiff_t>(((pos_ + i) % cap_) * ch_));
	}
	shm_->writePos.store(pos_ + frames, std::memory_order_release);

	const bool helper = shm_->ready.load(std::memory_order_acquire) != 0 &&
		!Older(now, shm_->helperTick.load(std::memory_order_relaxed), kHelperStale);
	if (mix_ == 0 && want && helper)
	{
		delay_ = want;
		start_ = pos_;
		gated_ = pos_ != 0;
		stemGain_ = 0;
		if (pos_ == 0)
			mix_ = 1;   // 스트림 처음부터: 원음이 잠깐 새어 나오지 않게
	}
	const bool on = want == delay_ && want && helper;   // 길이를 바꾸면 한 번 껐다가 새 길이로
	if (mix_ == 0 && !on)
	{
		shm_->active.store(0, std::memory_order_relaxed);
		pos_ += frames;
		return;
	}
	const bool haveStems = shm_->stemGen.load(std::memory_order_acquire) == gen_;
	const uint64_t stemEnd = haveStems ? shm_->stemPos.load(std::memory_order_acquire) : 0;
	const double dm = 1.0 / fade_, dg = 1.0 / stemFade_;
	uint64_t hushTo = shm_->hushGen.load(std::memory_order_acquire) == gen_ ? shm_->hushTo.load(std::memory_order_relaxed) : 0;
	if (hushTo > pos_ + frames)   // 아직 받지도 않은 소리까지는 안 끔 (값이 이상해도 소리가 계속 안 나오는 일이 없게)
		hushTo = 0;
	uint64_t missed = 0;
	for (int i = 0; i < frames; i++)
	{
		mix_ = on ? (std::min)(1.0, mix_ + dm) : (std::max)(0.0, mix_ - dm);
		const int64_t idx = static_cast<int64_t>(pos_ + i) - static_cast<int64_t>(delay_);
		double gate = 0;
		if (idx >= static_cast<int64_t>(start_))
			gate = gated_ ? (std::min)(1.0, static_cast<double>(idx - static_cast<int64_t>(start_) + 1) * dm) : 1.0;
		const float* live = (through ? through : in) + static_cast<size_t>(i) * ch_;
		const float* old = idx >= 0 ? &line_[(static_cast<size_t>(idx) % cap_) * ch_] : nullptr;
		hush_ = idx < static_cast<int64_t>(hushTo) ? (std::max)(0.0, hush_ - dm) : (std::min)(1.0, hush_ + dm);
		const double wet = mix_ * gate * hush_;
		const float lv = level ? level->GainFor(i - static_cast<int64_t>(delay_)) : 1.0f;
		float top = 0;
		for (int c = 0; old && c < ch_; c++)
			top = (std::max)(top, std::fabs(old[c]));
		quietOut_ = top < kQuiet ? quietOut_ + 1 : 0;
		for (int c = 0; c < ch_; c++)
			dry_[static_cast<size_t>(i) * ch_ + c] = static_cast<float>(live[c] * (1.0 - mix_) + (old ? old[c] * lv * wet : 0.0));
		// 스템이 곧 끊기면 미리 줄이고(10 ms), 다시 오면 서서히
		const bool ok = idx >= 0 && static_cast<uint64_t>(idx) + stemFade_ < stemEnd &&
			stemEnd - static_cast<uint64_t>(idx) < kStemRing - 4096;
		stemGain_ = ok ? (std::min)(1.0, stemGain_ + dg) : (std::max)(0.0, stemGain_ - dg);
		if (!ok && wet > 0)
			missed++;
		const float g = static_cast<float>(stemGain_ * wet);
		const uint32_t k = static_cast<uint32_t>(idx) & mask;
		for (int s = 0; s < kStemChannels; s++)
			stems_[s][static_cast<size_t>(i)] = g > 0 && idx >= 0 ? shm_->stem[s][k] * lv * g : 0.0f;
	}
	if (missed)
		shm_->missed.fetch_add(missed, std::memory_order_relaxed);
	shm_->active.store(mix_ > 0 ? 1u : 0u, std::memory_order_relaxed);
	pos_ += frames;
	out.dry = dry_.data();
	for (int s = 0; s < kStemChannels; s++)
		out.stems[s] = stems_[s].data();
}
}  // namespace ddk
