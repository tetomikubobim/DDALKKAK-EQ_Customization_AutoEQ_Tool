#include "Tube.h"

#include "TubeTables.h"

#include <algorithm>
#include <cmath>

namespace ddk
{
namespace
{
constexpr double kPi = 3.14159265358979323846;
constexpr double kMusic = 0.2;    // 크기를 맞추는 기준: 음악쯤 되는 잡음 (-14 dBFS)
constexpr double kDcHz = 7.5;     // 끝에서 직류를 빼는 곳 (잰 기기와 같음)
constexpr int kFine = 8192;       // 곡선을 고르게 다시 나눈 칸

// 또렷함의 코일 회로 (저항 · 코일 · 콘덴서): 1 + 1 / (R + s L + 1 / (s C)), s = j · kHz. 노브는 저항만 줄임 (ln R, 10 % 마다). app/core/tube.py 와 같은 값
// 크기 맞춤, 그리고 표(TubeTables.h)에 없는 샘플레이트에서 씀
constexpr double kL = 0.03986, kC = 0.61584;
constexpr double kLnR[11] = {2.322, 1.970, 1.618, 1.259, 0.901, 0.532, 0.160, -0.231, -0.647, -1.099, -1.597};

double Clamp(double v, double lo, double hi) { return (std::max)(lo, (std::min)(hi, v)); }

double Resistance(double clear)
{
	const double pos = clear / 10;
	const int i = (std::min)(static_cast<int>(pos), 9);
	return std::exp(kLnR[i] + (kLnR[i + 1] - kLnR[i]) * (pos - i));
}

// 음악이 지나갈 때 또렷함이 키우는 크기 (배율). 음악 = corner(kHz)부터 옥타브마다 점점 작아지는 소리.
// 1.5 = 실제 크기, 3 = 귀에 들리는 크기 (K-가중. 곡 세 개로 맞춰 봄)
double CoilGain(double r, double corner)
{
	double sum = 0, power = 0;
	for (double f = 0.05; f < 16; f *= std::pow(2.0, 1.0 / 6))
	{
		const double w = 1 / (1 + (f / corner) * (f / corner)), x = f * kL - 1 / (f * kC);
		sum += w, power += w * ((r + 1) * (r + 1) + x * x) / (r * r + x * x);
	}
	return std::sqrt(power / sum);
}

// 표에서 노브 자리의 값 (칸 사이는 곧게)
double At(const double* row, int stride, double knob)
{
	const double pos = knob / 100 * (kTubeSteps - 1);
	const int i = (std::min)(static_cast<int>(pos), kTubeSteps - 2);
	return row[i * stride] + (row[(i + 1) * stride] - row[i * stride]) * (pos - i);
}

// 표에서 제일 가까운 샘플레이트
int NearestRate(double fs)
{
	int best = 0;
	for (int i = 1; i < kTubeRates; i++)
		if (std::fabs(std::log(fs / kTubeRate[i])) < std::fabs(std::log(fs / kTubeRate[best])))
			best = i;
	return best;
}
}

void Tube::Init(const TubeParams& p, double fs, int channels)
{
	const double warm = Clamp(p.warm, 0, 100), clear = Clamp(p.clear, 0, 100);
	active_ = channels > 0 && (warm > 0 || clear > 0);
	warm_ = warm > 0;
	gain_ = linearGain_ = 1;
	if (!active_)
		return;
	ch_.assign(static_cast<size_t>(channels), Channel());
	factor_ = fs < 64000 ? 4 : fs < 128000 ? 2 : 1;
	const int n = 2 * kTaps * factor_ + 1;
	fir_.assign(static_cast<size_t>(n), 0);
	double sum = 0;
	for (int i = 0; i < n; i++)
	{
		const double t = i - (n - 1) / 2.0, c = 0.47 / factor_, w = 2 * kPi * i / (n - 1);
		fir_[static_cast<size_t>(i)] = (t == 0 ? 2 * c : std::sin(2 * kPi * c * t) / (kPi * t)) * (0.42 - 0.5 * std::cos(w) + 0.08 * std::cos(2 * w));
		sum += fir_[static_cast<size_t>(i)];
	}
	for (double& v : fir_)
		v /= sum;
	for (Channel& c : ch_)
	{
		c.up.assign(static_cast<size_t>(2 * kTaps + kBlock), 0);
		c.down.assign(static_cast<size_t>((2 * kTaps + kBlock) * factor_), 0);
	}

	// 고음 덜기 (한 극). 표에 없는 샘플레이트면 12 kHz 에서 같은 만큼 덜게 옮김
	const int rate = NearestRate(fs);
	const bool listed = fs == kTubeRate[rate];
	double p1 = At(kTubeSoft[rate], 1, warm);
	if (!listed)
	{
		const double ratio = std::sin(kPi * 12000 / kTubeRate[rate]) / std::sin(kPi * (std::min)(12000 / fs, 0.5));
		const double a = p1 / ((1 - p1) * (1 - p1)) * ratio * ratio;
		p1 = (1 + 2 * a - std::sqrt(1 + 4 * a)) / (2 * a);
	}
	soft_ = Bq{1 - p1, 0, 0, -p1, 0};

	coil_ = Bq();
	double level = kMusic, louder = 1;
	if (clear > 0)
	{
		const double r = Resistance(clear);
		if (listed)
		{
			const double* t = kTubeCoil[rate][0];
			coil_ = Bq{At(t, 5, clear), At(t + 1, 5, clear), At(t + 2, 5, clear), At(t + 3, 5, clear), At(t + 4, 5, clear)};
		}
		else
		{
			const double k = fs / (kPi * 1000), lc = kL * kC * k * k, a0 = lc + r * kC * k + 1;
			coil_.b0 = (lc + (r + 1) * kC * k + 1) / a0;
			coil_.b1 = coil_.a1 = 2 * (1 - lc) / a0;
			coil_.b2 = (lc - (r + 1) * kC * k + 1) / a0;
			coil_.a2 = (lc - r * kC * k + 1) / a0;
		}
		const double real = CoilGain(r, 1.5), heard = CoilGain(r, 3);
		linearGain_ = 1 / heard;
		level *= real, louder = heard / real;
	}
	const double w = std::exp(-2 * kPi * kDcHz / fs);
	end_ = Bq{(1 + w) / 2, -(1 + w) / 2, 0, -w, 0};
	gain_ = linearGain_;
	if (!warm_)
		return;

	// 노브 자리의 곡선을 고른 간격으로 (칸 사이는 매끄럽게 이어야 없던 배음이 안 생김)
	const double pos = warm / 100 * (kTubeSteps - 1);
	const int step = (std::min)(static_cast<int>(pos), kTubeSteps - 2);
	const auto at = [&](int i) {
		if (i < 0)
			i = 0;
		if (i > kTubePoints - 1)
			i = kTubePoints - 1;
		return kTubeCurves[step][i] + (static_cast<double>(kTubeCurves[step + 1][i]) - kTubeCurves[step][i]) * (pos - step);
	};
	curve_.assign(static_cast<size_t>(kFine) + 1, 0);
	for (int i = 0; i <= kFine; i++)
	{
		const double x = (2.0 * i / kFine - 1) * kTubeRange;
		const double u = Clamp((std::asinh(x * kTubeBend) / std::asinh(kTubeRange * kTubeBend) + 1) / 2 * (kTubePoints - 1), 0, kTubePoints - 1);
		const int k = (std::min)(static_cast<int>(u), kTubePoints - 2);
		const double t = u - k, a = at(k - 1), b = at(k), c = at(k + 1), d = at(k + 2);
		curve_[static_cast<size_t>(i)] = b + t / 2 * (c - a + t * (2 * a - 5 * b + 4 * c - d + t * (3 * (b - c) + d - a)));
	}
	// 정규분포 잡음이 지나갈 때의 크기 (직류는 뺌)
	double sw = 0, m = 0, e = 0;
	for (int i = -500; i <= 500; i++)
	{
		const double t = i / 100.0, g = std::exp(-t * t / 2), y = Curve(t * level);
		sw += g, m += g * y, e += g * y * y;
	}
	m /= sw;
	gain_ = kMusic / std::sqrt((std::max)(1e-30, e / sw - m * m)) / louder;
}

void Tube::Reset()
{
	for (Channel& c : ch_)
	{
		std::fill(c.up.begin(), c.up.end(), 0.0), std::fill(c.down.begin(), c.down.end(), 0.0);
		c.z = {};
	}
}

double Tube::Curve(double x) const
{
	const double pos = (x / kTubeRange + 1) / 2 * kFine;
	if (!(pos > 0))
		return curve_.front();
	if (pos >= kFine)
		return curve_.back();
	const size_t i = static_cast<size_t>(pos);
	return curve_[i] + (curve_[i + 1] - curve_[i]) * (pos - static_cast<double>(i));
}

double Tube::Run(const Bq& b, std::array<double, 2>& z, double x)
{
	const double y = b.b0 * x + z[0];
	z[0] = b.b1 * x - b.a1 * y + z[1];
	z[1] = b.b2 * x - b.a2 * y;
	return y;
}

void Tube::Run(Channel& c, double* x, int frames, bool linear)
{
	for (int i = 0; i < frames; i++)
	{
		if (!std::isfinite(x[i]))
			return;   // 그대로 내보냄: 엔진이 보고 모든 단계의 상태를 비움 (0 으로 가리면 앞 단계가 망가진 채 남아 소리가 안 돌아옴)
		x[i] = Clamp(x[i], -1000, 1000);
	}
	const bool bend = warm_ && !linear;
	for (int i = 0; i < frames; i++)
		x[i] = Run(soft_, c.z[1], Run(coil_, c.z[0], x[i]));
	if (factor_ == 1)
	{
		for (int i = 0; bend && i < frames; i++)
			x[i] = Curve(x[i]);
	}
	else
	{
		const int len = 2 * kTaps * factor_, hist = 2 * kTaps;
		std::copy(x, x + frames, c.up.begin() + hist);
		double* in = c.down.data() + len;
		for (int i = 0; i < frames; i++)
			for (int ph = 0; ph < factor_; ph++)
			{
				const double* s = c.up.data() + hist + i;
				double y = 0;
				for (int k = ph, j = 0; k <= len; k += factor_, j++)
					y += fir_[static_cast<size_t>(k)] * s[-j];
				in[i * factor_ + ph] = bend ? Curve(y * factor_) : y * factor_;
			}
		const double* h = fir_.data();
		for (int i = 0; i < frames; i++)
		{
			const double* s = in + i * factor_ - len;   // 필터가 좌우 대칭이라 뒤집을 필요 없음
			double y = 0;
			for (int k = 0; k <= len; k++)
				y += h[k] * s[k];
			x[i] = y;
		}
		std::copy(c.up.begin() + frames, c.up.begin() + frames + hist, c.up.begin());
		std::copy(c.down.begin() + frames * factor_, c.down.begin() + frames * factor_ + len, c.down.begin());
	}
	const double g = linear ? linearGain_ : gain_;
	for (int i = 0; i < frames; i++)
		x[i] = Run(end_, c.z[2], x[i]) * g;
}

void Tube::Process(double* const* x, int frames, bool linear)
{
	if (!active_)
		return;
	for (size_t k = 0; k < ch_.size(); k++)
		for (int at = 0; at < frames; at += kBlock)
			Run(ch_[k], x[k] + at, (std::min)(kBlock, frames - at), linear);
}
}
