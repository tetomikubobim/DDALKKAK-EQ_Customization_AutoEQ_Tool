// 음정(키) 바꾸기: 빠르기는 그대로 두고 음만 반음씩 올리거나 내림 (노래방).
//   KeyShift: Semitones -2
// 위상 보코더로 길이를 늘이거나 줄인 뒤 다시 표본화. 봉우리마다 주변 칸을 같은 만큼 돌려서(위상 묶음) 소리가 덜 번지고,
// 고른 채널을 모두 같은 만큼 돌려서 좌우 위치가 흔들리지 않음. 늘 Latency() 만큼 늦음 — 반음 0 이면 늦추기만 (같이 갈 소리를 맞추는 용도).
#pragma once

#include "Fft.h"

#include <algorithm>
#include <cmath>
#include <complex>
#include <cstdint>
#include <vector>

namespace ddk
{
class KeyShift
{
public:
	static constexpr double kMaxSemitones = 12;
	static constexpr int kTaps = 32, kPhases = 256, kOverlap = 8;

	// 앱의 app/core/karaoke.py key_delay 와 같아야 함 (가사 싱크)
	static int Size(double fs) { return NextPow2(static_cast<int>(std::ceil(fs * 0.06))); }
	static int LatencyFor(double fs) { return Size(fs) + Size(fs) / 4 + 64; }

	void Init(double semitones, double fs, int channels)
	{
		n_ = Size(fs);
		hop_ = n_ / kOverlap;
		latency_ = LatencyFor(fs);
		mask_ = NextPow2(n_ * 3) - 1;
		shift_ = std::fabs(semitones) > 1e-6;
		ratio_ = std::pow(2.0, (std::max)(-kMaxSemitones, (std::min)(kMaxSemitones, semitones)) / 12);
		ch_.assign(static_cast<size_t>(channels), Channel());
		for (Channel& c : ch_)
		{
			c.in.assign(static_cast<size_t>(mask_) + 1, 0);
			if (!shift_)
				continue;
			c.out = c.in;
			c.x.resize(static_cast<size_t>(n_) / 2 + 1);
			c.lastX = c.y = c.x;
		}
		if (shift_)
		{
			fft_.Init(n_);
			norm_.assign(static_cast<size_t>(mask_) + 1, 0);
			time_.assign(static_cast<size_t>(n_), 0);
			power_.assign(static_cast<size_t>(n_) / 2 + 1, 0);
			window_.resize(static_cast<size_t>(n_));
			for (int i = 0; i < n_; i++)
				window_[static_cast<size_t>(i)] = 0.5 - 0.5 * std::cos(2 * kPi * i / n_);
			// 다시 표본화할 때 쓸 sinc (올릴 때는 겹쳐 접히지 않게 그만큼 낮은 데서 자름)
			const double cut = (std::min)(1.0, 1 / ratio_) * 0.96;
			table_.resize(static_cast<size_t>(kPhases + 1) * kTaps);
			for (int p = 0; p <= kPhases; p++)
			{
				double sum = 0, *row = &table_[static_cast<size_t>(p) * kTaps];
				for (int k = 0; k < kTaps; k++)
				{
					const double t = k - (kTaps / 2 - 1) - static_cast<double>(p) / kPhases;
					const double u = t / (kTaps / 2);
					const double w = std::fabs(u) >= 1 ? 0 : 0.42 + 0.5 * std::cos(kPi * u) + 0.08 * std::cos(2 * kPi * u);
					sum += row[k] = (std::fabs(t) < 1e-9 ? cut : std::sin(kPi * cut * t) / (kPi * t)) * w;
				}
				for (int k = 0; k < kTaps; k++)
					row[k] /= sum;
			}
		}
		Reset();
	}

	void Reset()
	{
		for (Channel& c : ch_)
		{
			std::fill(c.in.begin(), c.in.end(), 0.0);
			std::fill(c.out.begin(), c.out.end(), 0.0);
			std::fill(c.lastX.begin(), c.lastX.end(), Bin());
			std::fill(c.y.begin(), c.y.end(), Bin());
		}
		std::fill(norm_.begin(), norm_.end(), 0.0);
		at_ = n_;          // 앞의 n_ 개는 조용했던 것으로
		frame_ = 1;         // 0 번 토막은 그 조용한 n_ 개
		made_ = 0;
	}

	int Latency() const { return latency_; }

	void Process(double* const* x, int frames)
	{
		for (int i = 0; i < frames; i++)
		{
			const size_t w = static_cast<size_t>(at_ & mask_);
			for (size_t c = 0; c < ch_.size(); c++)
				ch_[c].in[w] = x[c][i];
			at_++;
			const int64_t from = at_ - 1 - latency_;      // 지금 내보낼 자리 (들어온 소리 기준)
			if (!shift_)
			{
				for (size_t c = 0; c < ch_.size(); c++)
					x[c][i] = ch_[c].in[static_cast<size_t>(from & mask_)];
				continue;
			}
			if (at_ == frame_ * hop_ + n_)
				Frame();
			const double p = ratio_ * static_cast<double>(from) + n_ * 0.5 * (1 - ratio_);
			const double base = std::floor(p);
			const int64_t first = static_cast<int64_t>(base) - (kTaps / 2 - 1);
			if (first < 0)
			{
				for (size_t c = 0; c < ch_.size(); c++)
					x[c][i] = 0;
				continue;
			}
			const double f = (p - base) * kPhases;
			const int row = static_cast<int>(f);
			const double mix = f - row, *a = &table_[static_cast<size_t>(row) * kTaps], *b = a + kTaps;
			for (size_t c = 0; c < ch_.size(); c++)
			{
				double y = 0;
				for (int k = 0; k < kTaps; k++)
					y += ch_[c].out[static_cast<size_t>((first + k) & mask_)] * (a[k] + mix * (b[k] - a[k]));
				x[c][i] = y;
			}
		}
	}

private:
	using Bin = std::complex<double>;
	static constexpr double kPi = 3.14159265358979323846;
	struct Channel
	{
		std::vector<double> in, out;
		std::vector<Bin> x, lastX, y;   // 이번 · 앞 토막의 스펙트럼, 내보낸 스펙트럼
	};

	int64_t Place(int64_t frame) const { return static_cast<int64_t>(std::llround(static_cast<double>(frame * hop_) * ratio_)); }

	void Frame()
	{
		const int half = n_ / 2;
		const int64_t t0 = frame_ * hop_, p0 = Place(frame_), p1 = Place(frame_ + 1);
		std::fill(power_.begin(), power_.end(), 0.0);
		double total = 0;
		for (Channel& c : ch_)
		{
			for (int i = 0; i < n_; i++)
				time_[static_cast<size_t>(i)] = c.in[static_cast<size_t>((t0 + i) & mask_)] * window_[static_cast<size_t>(i)];
			fft_.Forward(time_.data(), c.x.data());
			for (int k = 0; k <= half; k++)
				total += power_[static_cast<size_t>(k)] += std::norm(c.x[static_cast<size_t>(k)]);
		}
		const bool sound = total > 1e-12;
		if (sound)
			Lock(half, static_cast<double>(frame_ > 0 ? p0 - Place(frame_ - 1) : hop_));
		// 새로 닿는 자리를 비우고 더함
		for (int64_t p = made_; p < p0 + n_; p++)
		{
			norm_[static_cast<size_t>(p & mask_)] = 0;
			for (Channel& c : ch_)
				c.out[static_cast<size_t>(p & mask_)] = 0;
		}
		made_ = p0 + n_;
		for (Channel& c : ch_)
		{
			if (sound)
			{
				fft_.Inverse(c.y.data(), time_.data());
				for (int i = 0; i < n_; i++)
					c.out[static_cast<size_t>((p0 + i) & mask_)] += time_[static_cast<size_t>(i)] * window_[static_cast<size_t>(i)];
			}
			else
				std::fill(c.y.begin(), c.y.end(), Bin());
			std::swap(c.x, c.lastX);
		}
		for (int i = 0; i < n_; i++)
			norm_[static_cast<size_t>((p0 + i) & mask_)] += window_[static_cast<size_t>(i)] * window_[static_cast<size_t>(i)];
		for (int64_t p = p0; p < p1; p++)                 // 더 더할 것이 없는 자리: 창을 되돌림
		{
			const double g = 1 / (std::max)(0.05, norm_[static_cast<size_t>(p & mask_)]);
			for (Channel& c : ch_)
				c.out[static_cast<size_t>(p & mask_)] *= g;
		}
		frame_++;
	}

	// 봉우리마다 다음 토막까지 돌아갈 위상을 구해서 그 둘레를 모두 같은 만큼 돌림
	void Lock(int half, double step)
	{
		int from = 0, peak = -1;
		for (int k = 0; k <= half; k++)
		{
			const double v = power_[static_cast<size_t>(k)];
			const auto at = [&](int j) { return j < 0 || j > half ? 0.0 : power_[static_cast<size_t>(j)]; };
			if (!(v > 0 && v >= at(k - 1) && v > at(k + 1) && v >= at(k - 2) && v > at(k + 2)))
				continue;
			if (peak >= 0)
			{
				int low = peak;                           // 두 봉우리 사이의 가장 낮은 데에서 가름
				for (int j = peak + 1; j < k; j++)
					if (power_[static_cast<size_t>(j)] < power_[static_cast<size_t>(low)])
						low = j;
				Turn(peak, from, low, step);
				from = low;
			}
			peak = k;
		}
		Turn(peak < 0 ? 0 : peak, from, half + 1, step);
	}

	void Turn(int peak, int from, int to, double step)
	{
		const size_t k = static_cast<size_t>(peak);
		const Channel* lead = &ch_[0];
		for (const Channel& c : ch_)
			if (std::norm(c.x[k]) > std::norm(lead->x[k]))
				lead = &c;
		Bin turn(1, 0);
		if (std::norm(lead->lastX[k]) > 0 && std::norm(lead->y[k]) > 0)
		{
			const double now = std::arg(lead->x[k]), mid = 2 * kPi * peak / n_;
			double d = now - std::arg(lead->lastX[k]) - mid * hop_;
			d -= 2 * kPi * std::round(d / (2 * kPi));
			turn = std::polar(1.0, std::arg(lead->y[k]) + step * (mid + d / hop_) - now);
		}
		for (Channel& c : ch_)
			for (int j = from; j < to; j++)
				c.y[static_cast<size_t>(j)] = c.x[static_cast<size_t>(j)] * turn;
	}

	std::vector<Channel> ch_;
	RealFft fft_;
	std::vector<double> window_, table_, norm_, time_, power_;
	double ratio_ = 1;
	bool shift_ = false;
	int n_ = 0, hop_ = 0, latency_ = 0;
	int64_t mask_ = 0, at_ = 0, frame_ = 0, made_ = 0;   // at_: 받은 개수, made_: 비워 둔 데까지
};
}  // namespace ddk
