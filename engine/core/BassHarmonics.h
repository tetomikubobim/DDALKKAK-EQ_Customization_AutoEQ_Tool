// 작은 스피커용 저음: 못 내는 저음 대신 그 배음을 만들어 더함. 귀는 배음만 듣고도 원래 음의 저음을 느낌 (빠진 기본음 현상).
//   BassHarmonics: Freq 80 Amount 50 Original 100   (Freq: 이 주파수 아래의 저음을 옮김, Amount: 배음 0 ~ 100, Original: 원래 저음 0 ~ 100 %)
// 좌우를 합친 저음을 90도 어긋난 두 벌로 나눠 크기와 위상을 구하고, 그 위상을 2 ~ 6 배로 돌려 배음을 만듦
// → 배음의 비율이 소리 크기와 상관없이 일정하고, 직류나 엉뚱한 찌꺼기가 거의 없음. 늦어지지 않음.
#pragma once

#include "Biquad.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <vector>

namespace ddk
{
struct BassHarmonicsParams
{
	double freq = 80, amount = 50, original = 100;
};

class BassHarmonics
{
public:
	static constexpr int kFirst = 2, kLast = 6;
	static constexpr double kMatchDb = -21;    // 50 % 에서 배음 전체가 원래 저음(-12 dBFS)보다 이만큼 작음 (귀는 저음에 둔해서 이 정도로도 저음만큼 들림)
	static constexpr double kRangeDb = 24;     // 노브 0 ~ 100 의 폭
	static constexpr double kExpand = 0.23;    // 저음은 1 dB 에 더 많이 달라지게 들림 → 배음의 크기 차이를 그만큼 넓힘
	static constexpr double kExpandRef = 0.25; // 넓히기의 기준 크기 (-12 dBFS)
	static constexpr double kWarmMs = 60;      // 새로 만들어지면 배음이 제대로 나올 때까지 이만큼 (안 그러면 노브를 돌릴 때마다 저음이 끊김)

	void Init(const BassHarmonicsParams& p, double fs, int channels)
	{
		channels_ = channels;
		const double a = (std::max)(0.0, (std::min)(100.0, p.amount)), hz = (std::max)(32.0, (std::min)(256.0, p.freq));
		static const double kWeight[kLast - kFirst + 1] = {0.8, 1.0, 0.8, 0.5, 0.3};
		double sum = 0;
		for (double w : kWeight)
			sum += w * w;
		const double g = a > 0 ? std::pow(10.0, (kMatchDb + (a - 50) / 100 * kRangeDb) / 20) / std::sqrt(sum) : 0;
		for (size_t i = 0; i < weight_.size(); i++)
			weight_[i] = g * kWeight[i];
		const auto design = [fs](FilterType t, double fc, double q) {
			BiquadSpec s;
			s.type = t, s.fc = fc, s.width = q;
			return DesignBiquad(s, fs);
		};
		in_[0] = design(FilterType::LowPass, hz, 0.5412), in_[1] = design(FilterType::LowPass, hz, 1.3066);   // 4차 버터워스
		in_[2] = design(FilterType::HighPass, 20, 0.7071);
		out_ = design(FilterType::HighPass, hz, 0.7071);
		// 원래 저음 줄이기: 12 dB/oct 로우컷을 그만큼 섞음
		const double keep = (std::max)(0.0, (std::min)(100.0, p.original)) / 100;
		cut_ = keep < 1;
		dry_ = out_;
		dry_.b0 = keep + (1 - keep) * out_.b0;
		dry_.b1 = keep * out_.a1 + (1 - keep) * out_.b1;
		dry_.b2 = keep * out_.a2 + (1 - keep) * out_.b2;
		// 1차 올패스 세 개씩: 15 ~ 260 Hz 에서 두 벌의 위상 차이가 90도 ± 0.8도
		static const double kPole[2][3] = {{2.651, 30.432, 189.476}, {11.296, 74.688, 718.542}};
		for (int k = 0; k < 2; k++)
			for (int i = 0; i < 3; i++)
			{
				const double t = std::tan(3.14159265358979323846 * (std::min)(kPole[k][i], 0.45 * fs) / fs);
				pole_[k][i] = (t - 1) / (t + 1);
			}
		Reset();
	}
	bool Active() const { return weight_[0] > 0 || cut_; }
	void Reset()
	{
		zCut_.assign(static_cast<size_t>((std::max)(0, channels_)), State{});
		zIn_ = {}, zOut_ = {}, ap_ = {};
	}
	// measuring: 그래프를 잴 때 — 배음은 빼고 원래 저음을 줄인 것만
	void Process(double* const* x, int frames, bool measuring = false)
	{
		if (channels_ <= 0 || !Active())
			return;
		for (int i = 0; i < frames; i++)
		{
			double m = 0;
			for (int k = 0; k < channels_ && !measuring; k++)
				m += x[k][i];
			m /= channels_;
			for (size_t k = 0; k < in_.size(); k++)
				m = Run(in_[k], zIn_[k], m);
			const double re = Quadrature(0, m), im = Quadrature(1, m), e = re * re + im * im;
			double y = 0;
			if (e > 1e-14)
			{
				const double a = std::sqrt(e), c = re / a, s = im / a;
				double pr = c, pi = s;
				for (double w : weight_)   // 위상을 한 배씩 더 돌림
				{
					const double r = pr * c - pi * s;
					pi = pr * s + pi * c;
					pr = r;
					y += w * pr;
				}
				y *= a * std::pow((std::min)(a, 1.0) / kExpandRef, kExpand);
			}
			y = Run(out_, zOut_, y);
			for (int k = 0; k < channels_; k++)
				x[k][i] = (cut_ ? Run(dry_, zCut_[static_cast<size_t>(k)], x[k][i]) : x[k][i]) + y;
		}
	}

private:
	using State = std::array<double, 2>;
	static double Run(const BiquadCoeffs& b, State& z, double x)
	{
		const double y = b.b0 * x + z[0];
		z[0] = b.b1 * x - b.a1 * y + z[1];
		z[1] = b.b2 * x - b.a2 * y;
		return y;
	}
	double Quadrature(int side, double x)
	{
		for (int i = 0; i < 3; i++)
		{
			State& z = ap_[static_cast<size_t>(side)][static_cast<size_t>(i)];
			const double y = pole_[side][i] * (x - z[1]) + z[0];
			z[0] = x, z[1] = y;
			x = y;
		}
		return x;
	}

	int channels_ = 0;
	std::array<double, kLast - kFirst + 1> weight_{};
	std::array<BiquadCoeffs, 3> in_;
	BiquadCoeffs out_, dry_;
	bool cut_ = false;
	std::vector<State> zCut_;
	double pole_[2][3] = {};
	std::array<State, 3> zIn_{};
	State zOut_{};
	std::array<std::array<State, 3>, 2> ap_{};
};
}
