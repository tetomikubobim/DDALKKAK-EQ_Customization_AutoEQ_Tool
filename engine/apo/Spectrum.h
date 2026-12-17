// 화면용 스펙트럼: 나가는 소리(앞 두 채널의 평균)를 대역별 크기로. 앱의 가사 탭이 가사 없는 곡에서 그림.
// 공유 메모리에는 대역 크기만 나감 (소리 자체는 안 나감). 오디오 스레드: 할당 · 잠금 없음, FFT 는 여러 블록에 나눠서.
#pragma once

#include "../core/Fft.h"
#include "Meter.h"

#include <cmath>
#include <complex>
#include <vector>

namespace ddk
{
class SpectrumTap
{
public:
	// 오디오 스레드 밖에서
	void Init(double fs)
	{
		n_ = fs <= 50000 ? 4096 : fs <= 100000 ? 8192 : fs <= 200000 ? 16384 : 32768;   // 약 85 ms
		hop_ = n_ / 4;
		fft_.Init(n_);
		ring_.assign(n_, 0.0f);
		win_.resize(n_);
		x_.assign(n_, 0.0);
		X_.assign(n_ / 2 + 1, {});
		for (int i = 0; i < n_; i++)
			win_[i] = 0.5 - 0.5 * std::cos(6.283185307179586 * i / n_);
		norm_ = 1.0 / (1.5 * (n_ / 4.0) * (n_ / 4.0));   // 진폭 1 인 사인 → 대역을 다 더한 힘이 1
		const double ratio = std::pow(kBandHigh / kBandLow, 1.0 / kMeterBands), bin = fs / n_;
		for (int b = 0; b <= kMeterBands; b++)
			edge_[b] = (std::min)(kBandLow * std::pow(ratio, b) / bin, n_ / 2 - 1.0);   // FFT 칸 단위
		pos_ = count_ = 0;
		step_ = -1;
	}

	// x 가 없으면 조용한 소리. 새로 계산이 끝나면 true (bands 에 씀)
	bool Feed(const float* x, int frames, int channels, float* bands)
	{
		if (!n_ || frames <= 0)
			return false;
		for (int i = 0; i < frames; i++)
		{
			float v = 0.0f;
			if (x)
			{
				const float* p = x + static_cast<size_t>(i) * channels;
				v = channels > 1 ? 0.5f * (p[0] + p[1]) : p[0];
				if (!(std::fabs(v) < 1e4f))   // NaN · 무한대
					v = 0.0f;
			}
			ring_[pos_] = v;
			pos_ = pos_ + 1 == n_ ? 0 : pos_ + 1;
		}
		count_ += frames;
		if (step_ < 0)
		{
			if (count_ < hop_)
				return false;
			count_ = 0;
			for (int i = 0; i < n_; i++)
				x_[i] = ring_[(pos_ + i) & (n_ - 1)] * win_[i];
			step_ = 0;
		}
		const int steps = fft_.Steps();
		int quota = static_cast<int>(static_cast<long long>(steps) * frames * 3 / (2 * hop_)) + 1;   // 다음 차례 전에 끝나게
		while (quota-- > 0 && step_ < steps)
			fft_.ForwardStep(step_++, x_.data(), X_.data());
		if (step_ < steps)
			return false;
		step_ = -1;
		for (int b = 0; b < kMeterBands; b++)
			bands[b] = static_cast<float>(std::sqrt(Power(edge_[b], edge_[b + 1]) * norm_));
		return true;
	}

private:
	double P(int k) const { return std::norm(X_[k]); }
	double Power(double lo, double hi) const   // 칸 lo ~ hi 의 힘
	{
		if (hi - lo < 1.0)   // 칸보다 좁은 낮은 대역은 두 칸 사이를 이어서
		{
			const double c = 0.5 * (lo + hi);
			const int k = static_cast<int>(c);
			return (P(k) + (P(k + 1) - P(k)) * (c - k)) * (hi - lo);
		}
		double s = 0;
		for (int k = static_cast<int>(lo + 0.5); k <= static_cast<int>(hi + 0.5); k++)
			s += P(k) * (std::max)(0.0, (std::min)(hi, k + 0.5) - (std::max)(lo, k - 0.5));
		return s;
	}

	int n_ = 0, hop_ = 0, pos_ = 0, count_ = 0, step_ = -1;
	double norm_ = 0, edge_[kMeterBands + 1] = {};
	RealFft fft_;
	std::vector<float> ring_;
	std::vector<double> win_, x_;
	std::vector<std::complex<double>> X_;
};
}  // namespace ddk
