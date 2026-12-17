// 안전 리미터 (Limiter: Ceiling -0.1): 맨 끝에서 0 dB 를 넘으려는 순간만 그만큼 부드럽게 줄임.
// 조금 미리 보고(kLookMs) 줄이므로 그만큼 소리가 늦음. 넘지 않는 동안은 값이 그대로 (늦기만 함).
// 모든 채널을 같은 만큼 줄임 (좌우 위치가 흔들리지 않게). 샘플 값 기준 (샘플 사이의 피크는 안 봄).
#pragma once

#include <algorithm>
#include <cmath>
#include <vector>

namespace ddk
{
class Limiter
{
public:
	static constexpr double kLookMs = 2.0, kReleaseMs = 120.0;

	void Init(double ceilingDb, double fs, int channels)
	{
		ceiling_ = std::pow(10.0, ceilingDb / 20.0);
		look_ = (std::max)(1, static_cast<int>(std::lround(fs * kLookMs / 1000.0)));
		release_ = 1.0 - std::exp(-1.0 / (fs * kReleaseMs / 1000.0));
		delay_.assign(static_cast<size_t>(look_) * channels, 0.0);
		win_ = look_ + 1;
		minAt_.assign(static_cast<size_t>(win_), 0);
		minVal_.assign(static_cast<size_t>(win_), 1.0);
		smooth_.assign(static_cast<size_t>(win_), 1.0);
		channels_ = channels;
		Reset();
	}
	int Delay() const { return look_; }

	void Reset()
	{
		std::fill(delay_.begin(), delay_.end(), 0.0);
		std::fill(smooth_.begin(), smooth_.end(), 1.0);
		pos_ = sPos_ = head_ = count_ = 0;
		n_ = 0;
		env_ = 1.0;
		sum_ = win_;
		ones_ = win_;
	}

	// x[채널][프레임] 을 제자리에서. 무한대 · NaN 이 있으면 그대로 NaN 을 내보냄 (엔진이 보고 상태를 비움).
	void Process(double* const* x, int frames)
	{
		for (int t = 0; t < frames; t++)
		{
			double peak = 0;
			for (int c = 0; c < channels_; c++)
			{
				const double a = std::fabs(x[c][t]);
				if (!std::isfinite(a))
				{
					x[c][t] = a;
					return;
				}
				peak = (std::max)(peak, a);
			}
			const double need = peak > ceiling_ ? ceiling_ / peak : 1.0;
			// 앞으로 나갈 look_ + 1 개에 필요한 것 가운데 가장 작은 값 (오름차순 줄)
			if (count_ > 0 && minAt_[static_cast<size_t>(head_)] + win_ <= n_)   // 오래된 것부터 빼야 자리가 남음
				head_ = (head_ + 1) % win_, count_--;
			while (count_ > 0 && minVal_[Slot(count_ - 1)] >= need)
				count_--;
			minVal_[Slot(count_)] = need;
			minAt_[Slot(count_)] = n_;
			count_++;
			n_++;
			const double hold = minVal_[head_];
			if (hold < env_)
				env_ = hold;
			else
			{
				env_ += (hold - env_) * release_;
				if (env_ > 1.0 - 1e-6)
					env_ = 1.0;
			}
			// 그 값을 같은 길이로 평균 → 피크가 나갈 때는 딱 필요한 만큼 내려와 있음
			sum_ += env_ - smooth_[sPos_];
			smooth_[sPos_] = env_;
			sPos_ = (sPos_ + 1) % win_;
			ones_ = env_ == 1.0 ? (std::min)(ones_ + 1, win_) : 0;
			if (ones_ == win_)
				sum_ = win_;   // 다 풀렸으면 정확히 1 (더하고 빼며 쌓인 오차도 지움)
			const double g = ones_ == win_ ? 1.0 : sum_ / win_;
			for (int c = 0; c < channels_; c++)
			{
				double& d = delay_[static_cast<size_t>(pos_) * channels_ + c];
				const double out = d;
				d = x[c][t];
				x[c][t] = g == 1.0 ? out : (std::max)(-ceiling_, (std::min)(ceiling_, out * g));
			}
			pos_ = (pos_ + 1) % look_;
		}
	}

	// 재는 중: 늦추기만
	void Bypass(double* const* x, int frames)
	{
		for (int t = 0; t < frames; t++)
		{
			for (int c = 0; c < channels_; c++)
				std::swap(delay_[static_cast<size_t>(pos_) * channels_ + c], x[c][t]);
			pos_ = (pos_ + 1) % look_;
		}
	}

private:
	size_t Slot(int k) const { return static_cast<size_t>((head_ + k) % win_); }

	double ceiling_ = 1, release_ = 0, env_ = 1, sum_ = 1;
	int look_ = 1, win_ = 2, channels_ = 0, pos_ = 0, sPos_ = 0, head_ = 0, count_ = 0, ones_ = 0;
	long long n_ = 0;
	std::vector<double> delay_, minVal_, smooth_;
	std::vector<long long> minAt_;
};
}  // namespace ddk
