// 자동 노멀라이즈 (설정 줄 'LevelMatch: On'): 들어온 소리의 크기를 재서 미터에 쓰고(앱이 곡마다 모음),
// 앱이 정한 만큼 맨 앞에서 줄이거나 키움. 설정 파일을 다시 읽지 않고 바꾸도록 작은 공유 메모리로 받음.
// 소리를 0.1초 늦춰서, 바라는 것보다 큰 소리(guardLufs)가 오면 나가기 전에 줄임. 줄인 것은 곡이 바뀔 때까지 그대로.
// 이름: Global\DDALKKAK_EQ_ctl_<장치 id 소문자>_<단계> (안 되면 Local\). 앱 = 쓰기, 엔진 = 읽기 (값은 범위를 확인하고 씀).
#pragma once

#include "Meter.h"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <vector>

namespace ddk
{
inline constexpr uint32_t kCtlMagic = 0x434B4444;   // "DDKC"
inline constexpr uint32_t kCtlVersion = 2;     // 2: guardLufs · song · songMs · playing
inline constexpr uint64_t kCtlStaleMs = 10000;      // 앱이 이만큼 말이 없으면 원래 크기로 천천히
inline constexpr float kLevelMin = -24.0f, kLevelMax = 12.0f;
inline constexpr double kLookSec = 0.1;

struct CtlShm
{
	uint32_t magic;
	uint32_t version;
	float gainDb;           // 앱이 바라는 크기 (dB)
	uint32_t glideMs;       // 거기까지 걸릴 시간
	uint64_t tick;          // 앱이 마지막으로 쓴 때 (GetTickCount64)
	float guardLufs;        // 0.1초 크기가 나갈 때 이보다 크면 줄임 (0 = 안 씀)
	uint32_t song;          // 곡이 바뀔 때마다 다른 값
	uint32_t songMs;        // 그때 새 곡이 이미 나온 시간 (그만큼은 되돌아봄)
	uint32_t playing;       // 0 = 멈춤 → 다른 소리에 줄이지 않게 새로 안 봄
	uint32_t reserved[6];
};

// BS.1770 K 가중 평균 제곱을 0.1초 칸으로
class LevelMeter
{
public:
	void Init(double fs)
	{
		const double pi = 3.14159265358979323846;
		{   // 머리 모양 (고역 선반)
			const double k = std::tan(pi * 1681.974450955533 / fs), q = 0.7071752369554196;
			const double vh = std::pow(10.0, 3.999843853973347 / 20), vb = std::pow(vh, 0.4996667741545416);
			const double a0 = 1 + k / q + k * k;
			f_[0] = {(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0};
		}
		{   // 저음 빼기
			const double k = std::tan(pi * 38.13547087602444 / fs), q = 0.5003270373238773, a0 = 1 + k / q + k * k;
			f_[1] = {1, -2, 1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0};
		}
		slot_ = (std::max)(1, static_cast<int>(std::lround(fs * 0.1)));
		hopLen_ = (std::max)(1, static_cast<int>(std::lround(fs * 0.01)));
		Reset();
	}
	void Reset()
	{
		for (auto& c : z_)
			for (auto& s : c)
				s[0] = s[1] = 0;
		n_ = 0;
		sum_ = 0;
		peak_ = 0;
		hopN_ = 0;
		hopSum_ = 0;
		for (double& h : hop_)
			h = 0;
		wins_ = 0;
	}
	// 0.1초 크기를 0.01초마다 (평균 제곱). 지금까지 Wins() 개, 뒤에서부터 kWins 개까지 남아 있음
	static constexpr int kWins = 320;
	uint64_t Wins() const { return wins_; }
	double Win(uint64_t i) const { return i < wins_ && i + kWins >= wins_ ? win_[i % kWins] : 0; }
	void Feed(const float* in, int frames, int ch, MeterShm& m)
	{
		const int n = (std::min)(ch, kMeterChannels);
		for (int i = 0; i < frames; i++)
		{
			for (int c = 0; c < n; c++)
			{
				double x = in[static_cast<size_t>(i) * ch + c];
				if (!std::isfinite(x))
				{
					Reset();
					return;
				}
				peak_ = (std::max)(peak_, std::fabs(x));
				for (int k = 0; k < 2; k++)
				{
					const F& f = f_[k];
					double* z = z_[c][k];
					const double y = f.b0 * x + z[0];
					z[0] = f.b1 * x - f.a1 * y + z[1];
					z[1] = f.b2 * x - f.a2 * y;
					x = y;
				}
				const double p = (n < 6 || c < 3 ? 1.0 : c == 3 ? 0.0 : 1.41) * x * x;   // 5.1 · 7.1: 저음 채널은 안 세고 옆 · 뒤는 더
				sum_ += p;
				hopSum_ += p;
			}
			if (++hopN_ >= hopLen_)
			{
				hop_[wins_ % 10] = hopSum_ / hopN_;
				double s = 0;
				for (double h : hop_)
					s += h;
				win_[wins_ % kWins] = s / 10;
				wins_++;
				hopN_ = 0;
				hopSum_ = 0;
			}
			if (++n_ >= slot_)
			{
				const uint32_t at = m.levelSeq % kLevelSlots;
				m.level[at] = static_cast<float>(sum_ / n_);
				m.levelPeak[at] = static_cast<float>(peak_);
				MemoryBarrier();
				m.levelSeq++;
				n_ = 0;
				sum_ = peak_ = 0;
			}
		}
		for (auto& c : z_)
			for (auto& s : c)
				for (double& v : s)
					if (std::fabs(v) < 1e-30)
						v = 0;
	}

private:
	struct F
	{
		double b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0;
	};
	F f_[2];
	double z_[kMeterChannels][2][2] = {};
	int slot_ = 4800, n_ = 0;
	double sum_ = 0, peak_ = 0;
	int hopLen_ = 480, hopN_ = 0;
	double hopSum_ = 0, hop_[10] = {}, win_[kWins] = {};
	uint64_t wins_ = 0;
};

// 크기를 부드럽게 바꿈 (dB 로 곧게)
class LevelGain
{
public:
	void Init(double fs) { fs_ = fs, db_ = to_ = asked_ = 0, step_ = 0; }
	bool Flat() const { return db_ == 0 && to_ == 0; }
	double Db() const { return db_; }
	double Target() const { return to_; }
	void Set(double db, double ms)
	{
		if (!std::isfinite(db))
			return;
		db = (std::max)(static_cast<double>(kLevelMin), (std::min)(static_cast<double>(kLevelMax), db));
		if (db == asked_)
			return;
		to_ = asked_ = db;
		step_ = (to_ - db_) / ((std::max)(20.0, (std::min)(60000.0, ms)) * fs_ / 1000);
	}
	// gains: 샘플마다 건 배수를 적음
	void Run(const float* in, float* out, float* gains, int frames, int ch)
	{
		double g = std::pow(10.0, db_ / 20);
		for (int i = 0; i < frames; i++)
		{
			if (db_ != to_)
			{
				db_ += step_;
				if ((step_ >= 0) == (db_ >= to_))
					db_ = to_;
				g = std::pow(10.0, db_ / 20);
			}
			if (db_ > 0)   // 키워 둔 채로 큰 곡이 시작됨 (앱은 0.4초쯤 뒤에 앎) → 깨지지 않게 바로 내리고, 앱이 새로 말할 때까지 그대로
			{
				float peak = 0;
				for (int c = 0; c < ch; c++)
					peak = (std::max)(peak, std::fabs(in[static_cast<size_t>(i) * ch + c]));
				if (peak * g > 0.99)
				{
					db_ = to_ = (std::max)(0.0, 20 * std::log10(0.99 / peak));
					g = std::pow(10.0, db_ / 20);
				}
			}
			gains[i] = static_cast<float>(g);
			for (int c = 0; c < ch; c++)
				out[static_cast<size_t>(i) * ch + c] = static_cast<float>(in[static_cast<size_t>(i) * ch + c] * g);
		}
	}

private:
	double fs_ = 48000, db_ = 0, to_ = 0, asked_ = 0, step_ = 0;
};

// 재기 + 늦추기 + 크기. 오디오 스레드 (Init 만 밖에서)
class LevelStage
{
public:
	void Init(double fs, int channels, int maxFrames, double maxDelaySec)
	{
		ch_ = channels;
		look_ = (std::max)(1, static_cast<int>(std::lround(fs * kLookSec)));
		fade_ = 1.0 / (std::max)(1.0, fs * 0.02);
		meter_.Init(fs);
		gain_.Init(fs);
		line_.assign(static_cast<size_t>(look_) * channels, 0.0f);
		buf_.assign(static_cast<size_t>(maxFrames) * channels, 0.0f);
		now_.assign(static_cast<size_t>(maxFrames), 1.0f);
		past_.assign(static_cast<size_t>(maxDelaySec * fs) + look_ + maxFrames + 16, 1.0f);
		pos_ = 0;
		mix_ = 0;
		hold_ = 0;
		top_ = 0;
		seen_ = 0;
		started_ = false;
	}
	bool Active() const { return mix_ > 0 || hold_ > 0 || !gain_.Flat(); }
	int LookFrames() const { return mix_ > 0 ? look_ : 0; }
	double Db() const { return gain_.Db(); }

	// ctl: 앱이 살아 있을 때만 (아니면 nullptr). 돌려주는 것 = 늦추고 크기를 맞춘 소리 (안 쓰면 in 그대로)
	const float* Run(const float* in, int frames, bool on, const CtlShm* ctl, MeterShm* meter)
	{
		frames_ = frames;
		if (!on && !Active())
		{
			started_ = true;
			return in;
		}
		if (on && meter)
			meter_.Feed(in, frames, ch_, *meter);
		if (!on)
			gain_.Set(0, 200);
		else if (ctl)
			Follow(*ctl);
		else
			gain_.Set(0, 5000);   // 앱이 꺼짐
		if (on && !started_)
			mix_ = 1;             // 스트림 처음부터: 원음이 잠깐 새어 나오지 않게
		started_ = true;
		hold_ = on || mix_ > 0 || !gain_.Flat() ? static_cast<int64_t>(past_.size()) : hold_ - frames;   // 스템이 늦춰 둔 소리까지 제 크기로
		for (int i = 0; i < frames; i++)
		{
			mix_ = on ? (std::min)(1.0, mix_ + fade_) : (std::max)(0.0, mix_ - fade_);
			float* old = &line_[static_cast<size_t>((pos_ + i) % look_) * ch_];
			for (int c = 0; c < ch_; c++)
			{
				const size_t k = static_cast<size_t>(i) * ch_ + c;
				const float x = in[k];
				buf_[k] = mix_ >= 1 ? old[c] : mix_ <= 0 ? x : static_cast<float>(x * (1 - mix_) + old[c] * mix_);
				old[c] = x;
			}
		}
		gain_.Run(buf_.data(), buf_.data(), now_.data(), frames, ch_);
		for (int i = 0; i < frames; i++)
			past_[static_cast<size_t>((pos_ + i) % past_.size())] = now_[static_cast<size_t>(i)];
		pos_ += frames;
		return buf_.data();
	}
	// 이 블록의 at 번째에 들어온 소리(앞 블록이면 음수)에 걸 배수 — 스템처럼 스스로 늦추는 쪽이 씀 (Run 뒤에)
	float GainFor(int64_t at) const
	{
		if (!Active())
			return 1.0f;
		const int64_t t = static_cast<int64_t>(pos_) - frames_ + (std::min)(at + look_, static_cast<int64_t>(frames_) - 1);
		return t < 0 || t + static_cast<int64_t>(past_.size()) < static_cast<int64_t>(pos_) ? 1.0f : past_[static_cast<size_t>(t) % past_.size()];
	}

private:
	void Follow(const CtlShm& c)
	{
		const uint64_t wins = meter_.Wins();
		if (c.song != song_)
		{
			song_ = c.song;
			top_ = 0;
			const uint64_t back = c.songMs > 150 ? (std::min)((c.songMs - 150) / 10u, static_cast<uint32_t>(LevelMeter::kWins)) : 0;   // 앞 곡이 안 섞이게 조금 덜
			seen_ = wins - (std::min)(wins, back);
		}
		if (c.playing)
			for (uint64_t i = (std::max)(seen_, wins > LevelMeter::kWins ? wins - LevelMeter::kWins : 0); i < wins; i++)
				top_ = (std::max)(top_, meter_.Win(i));
		seen_ = wins;
		double db = c.gainDb;
		bool cut = false;
		if (std::isfinite(c.guardLufs) && c.guardLufs < 0 && top_ > 0)
		{
			const double most = c.guardLufs + 0.691 - 10 * std::log10(top_);
			if (most < db)
				db = most, cut = true;
		}
		gain_.Set(db, cut && db < gain_.Target() ? 20 : c.glideMs);
	}

	LevelMeter meter_;
	LevelGain gain_;
	std::vector<float> line_, buf_, now_, past_;   // 늦춤 줄 [look][ch] · 나갈 소리 · 이번 배수 · 지난 배수
	uint64_t pos_ = 0, seen_ = 0;
	int64_t hold_ = 0;
	int ch_ = 2, look_ = 4800, frames_ = 0;
	double mix_ = 0, fade_ = 0.001, top_ = 0;      // top_ = 이 곡에서 가장 큰 0.1초 (평균 제곱)
	uint32_t song_ = 0;
	bool started_ = false;
};
}  // namespace ddk
