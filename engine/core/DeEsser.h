// 디에서: 치찰음('ㅅ' · 'ㅊ')이 튀는 순간만 그 대역을 줄임.
//   DeEsser: Amount 50 Freq 7000
// 치찰음 대역과 목소리 대역(1 kHz 근처)의 크기를 견주므로 볼륨을 바꿔도 똑같이 걸림. 모든 채널을 같은 만큼 줄임 (좌우 위치가 흔들리지 않게).
// 안 줄일 때는 들어온 값 그대로 (위상도 그대로), 늦어지지 않음. out = x − (1 − g)·BP(x) → 종 모양으로 g 만큼 내려감.
#pragma once

#include "Biquad.h"

#include <algorithm>
#include <cmath>
#include <vector>

namespace ddk
{
struct DeEsserParams
{
	double amount = 50, freq = 7000;   // 0~100 %, 3000~12000 Hz
};

class DeEsser
{
public:
	static constexpr double kBandQ = 0.9, kRefHz = 1000, kRefQ = 0.45, kKnee = 6, kSlope = 0.75;
	static constexpr double kFloor = 1e-6;   // 이보다 작은 소리(-60 dB)는 안 건드림
	static constexpr int kStep = 8;          // 이만큼마다 얼마나 줄일지 계산

	void Init(const DeEsserParams& p, double fs, int channels)
	{
		const double a = (std::max)(0.0, (std::min)(100.0, p.amount)) / 100;
		threshold_ = -3 - 15 * a;            // 목소리 대역보다 이만큼 작을 때부터
		most_ = 16 * a;                      // 많아야 이만큼 (dB)
		band_ = Design((std::max)(3000.0, (std::min)(12000.0, p.freq)), kBandQ, fs);
		ref_ = Design(kRefHz, kRefQ, fs);
		ch_.assign(static_cast<size_t>(channels), Channel());
		const auto k = [fs](double ms) { return 1 - std::exp(-1000.0 / (fs * ms)); };
		bandUp_ = k(6), bandDown_ = k(25), refUp_ = k(3), refDown_ = k(250);
		gainUp_ = k(50), gainDown_ = k(1);
		Reset();
	}
	void Reset()
	{
		for (Channel& c : ch_)
			c = Channel();
		eBand_ = eRef_ = 0;
		gain_ = want_ = 1;
		step_ = 0;
	}
	void Process(double* const* x, int frames)
	{
		if (most_ <= 0)
			return;
		for (int i = 0; i < frames; i++)
		{
			double b2 = 0, r2 = 0;
			for (size_t k = 0; k < ch_.size(); k++)
			{
				Channel& c = ch_[k];
				c.out = c.band.Run(band_, x[k][i]);
				const double r = c.ref.Run(ref_, x[k][i]);
				b2 += c.out * c.out;
				r2 += r * r;
			}
			eBand_ += (b2 > eBand_ ? bandUp_ : bandDown_) * (b2 - eBand_);
			eRef_ += (r2 > eRef_ ? refUp_ : refDown_) * (r2 - eRef_);
			if (++step_ >= kStep)
			{
				step_ = 0;
				want_ = 1;
				if (eBand_ > kFloor * static_cast<double>(ch_.size()))
				{
					const double over = 10 * std::log10(eBand_ / (eRef_ + 1e-12)) - threshold_;
					const double o = over <= -kKnee / 2 ? 0 : over < kKnee / 2 ? (over + kKnee / 2) * (over + kKnee / 2) / (2 * kKnee) : over;
					if (o > 0)
						want_ = std::pow(10.0, -(std::min)(most_, o * kSlope) / 20);
				}
			}
			gain_ += (want_ < gain_ ? gainDown_ : gainUp_) * (want_ - gain_);
			if (want_ == 1 && gain_ > 1 - 1e-5)
				gain_ = 1;
			if (gain_ != 1)
				for (size_t k = 0; k < ch_.size(); k++)
					x[k][i] -= (1 - gain_) * ch_[k].out;
		}
		for (Channel& c : ch_)
			c.band.Clean(), c.ref.Clean();
	}
	double GainDb() const { return 20 * std::log10(gain_); }

private:
	struct State
	{
		double z1 = 0, z2 = 0;
		double Run(const BiquadCoeffs& c, double in)
		{
			const double y = c.b0 * in + z1;
			z1 = c.b1 * in - c.a1 * y + z2;
			z2 = c.b2 * in - c.a2 * y;
			return y;
		}
		void Clean()
		{
			if (std::fabs(z1) < 1e-30)
				z1 = 0;
			if (std::fabs(z2) < 1e-30)
				z2 = 0;
		}
	};
	struct Channel
	{
		State band, ref;
		double out = 0;
	};
	static BiquadCoeffs Design(double f, double q, double fs)
	{
		BiquadSpec s;
		s.type = FilterType::BandPass;
		s.fc = (std::min)(f, 0.45 * fs);
		s.width = q;
		return DesignBiquad(s, fs);
	}

	std::vector<Channel> ch_;
	BiquadCoeffs band_, ref_;
	double threshold_ = 0, most_ = 0;
	double bandUp_ = 0, bandDown_ = 0, refUp_ = 0, refDown_ = 0, gainUp_ = 0, gainDown_ = 0;
	double eBand_ = 0, eRef_ = 0, gain_ = 1, want_ = 1;
	int step_ = 0;
};
}  // namespace ddk
