#include "Vital.h"

#include <algorithm>
#include <cmath>
#include <complex>
#include <iterator>

namespace ddk
{
namespace
{
const double kPi = 3.14159265358979323846;
// 공개된 실물 녹음(처리 전 · 후)과 실측 곡선에 한꺼번에 맞춘 값
const double kSide = 0.72;                              // Process 최대에서 빼는 '거른 신호'의 크기 (중역이 그만큼 작아짐)
const double kTop = 14450, kLead = 1.25;                // 거른 신호의 저역통과 (1 + 1.25s) / (s² + s/Q + 1): 주파수는 그대로, 폭(Q)만 Mid-Hi Tune 으로
const double kTune[] = {1000, 1500, 2500, 3000, 5000, 8000, 14000, 22000};              // 노브 눈금 → Q (Tube 모델 매뉴얼의 그래프)
const double kTuneQ[] = {0.245, 0.252, 0.262, 0.28, 0.37, 0.65, 0.745, 0.752};
const double kBass = 57, kBassQ = 0.99, kDip = 1.16;    // Bass 가 가운데여도 57 Hz 를 이만큼 더 뺌
const double kShelf = 131, kPeak = 10.4;                // Bass 노브: 선반 + 선반을 지난 57 Hz
const double kSoft = 0.45, kTight = 0.33, kBassTaper = 1.3;   // 노브 끝의 세기, 가운데 근처를 촘촘하게
const double kLc = 0.92, kLcQ = 0.79;                   // LC-EQ 최대: 위는 +5.7 dB
const double kWide = 0.65;                              // Stereo Expander 최대: 좌우 차이 2.3배
const double kBias = 0.35;                              // 진공관 모양의 비대칭 (짝수 배음)

BiquadCoeffs Design2(FilterType t, double f, double q, double fs)
{
	BiquadSpec s;
	s.type = t;
	s.fc = (std::min)(f, 0.45 * fs);
	s.width = q;
	return DesignBiquad(s, fs);
}

BiquadCoeffs Design1(bool high, double f, double fs)
{
	const double t = std::tan(kPi * (std::min)(f, 0.45 * fs) / fs), a0 = 1 + t;
	BiquadCoeffs c;
	c.b0 = (high ? 1 : t) / a0;
	c.b1 = (high ? -1 : t) / a0;
	c.a1 = (t - 1) / a0;
	return c;
}

std::complex<double> At(const BiquadCoeffs& c, double f, double fs)
{
	const std::complex<double> z = std::polar(1.0, -2 * kPi * f / fs), z2 = z * z;
	return (c.b0 + c.b1 * z + c.b2 * z2) / (1.0 + c.a1 * z + c.a2 * z2);
}

// 거른 신호의 저역통과. 14 kHz 라 쌍선형 변환은 중역까지 어긋남 → 극은 그대로 옮기고 분자를 20 kHz 까지 맞춤 (크기 · 위상)
BiquadCoeffs DesignTop(double q, double fs)
{
	using Cx = std::complex<double>;
	const double w = 2 * kPi * kTop / fs;
	const Cx r = std::sqrt(Cx(0.25 / (q * q) - 1)), p1 = std::exp(w * (-0.5 / q + r)), p2 = std::exp(w * (-0.5 / q - r));
	BiquadCoeffs c;
	c.a1 = -(p1 + p2).real();
	c.a2 = (p1 * p2).real();
	const double s = 1 + c.a1 + c.a2;   // 0 Hz 에서 1
	double uu = 0, vv = 0, uv = 0, uy = 0, vy = 0;
	for (int i = 0; i < 32; i++)
	{
		const double f = 200 * std::pow(100.0, i / 31.0);
		const Cx z = std::polar(1.0, -2 * kPi * f / fs), z2 = z * z, x(0, f / kTop);
		const Cx t = (1.0 + kLead * x) / (x * x + x / q + 1.0), a = 1.0 + c.a1 * z + c.a2 * z2;
		const double e = 1 / (std::abs(a) * (std::abs(1.0 - kSide * t) + 0.02));   // 원음에서 빼고 남는 것이 작은 곳을 더 정확히
		const Cx u = (1.0 - z2) * e, v = (z - z2) * e, y = (t * a - s * z2) * e;
		auto dot = [](Cx m, Cx n) { return (m * std::conj(n)).real(); };
		uu += dot(u, u), vv += dot(v, v), uv += dot(u, v), uy += dot(u, y), vy += dot(v, y);
	}
	const double d = uu * vv - uv * uv;
	c.b0 = (uy * vv - vy * uv) / d;
	c.b1 = (vy * uu - uy * uv) / d;
	c.b2 = s - c.b0 - c.b1;
	return c;
}

// 작은 소리에서 기울기 1 인 비대칭 tanh 에서 원래 신호를 뺀 것 = 새로 생긴 배음 (+ 큰 소리에서 눌린 만큼)
struct Tube
{
	double k, off = std::tanh(kBias), norm = 1 - off * off;
	double Added(double x) const { return (std::tanh(k * x + kBias) - off) / (norm * k) - x; }
};

// LC 필터의 코일이 포화될 때: 위아래가 같아서 홀수 배음
struct Coil
{
	double k;
	double Added(double x) const { return std::tanh(k * x) / k - x; }
};
}  // namespace

// ---------- 2배 올림 · 내림 ----------
void HalfBand::Init(int coefs, double transition)
{
	double k = std::tan((1 - transition * 2) * kPi / 4);
	k *= k;
	const double r = std::sqrt(std::sqrt(1 - k * k));
	const double e = 0.5 * (1 - r) / (1 + r), e4 = e * e * e * e;
	const double q = e * (1 + e4 * (2 + e4 * (15 + 150 * e4)));
	const int order = coefs * 2 + 1;
	a_.assign(static_cast<size_t>(coefs), 0.0);
	for (int c = 1; c <= coefs; c++)
	{
		double num = 0, den = 0.5;
		for (int i = 0; i < 12; i++)
		{
			const double sg = i % 2 ? -1 : 1;
			num += sg * std::pow(q, i * (i + 1)) * std::sin((i * 2 + 1) * c * kPi / order);
			if (i)
				den += sg * std::pow(q, i * i) * std::cos(i * 2 * c * kPi / order);
		}
		const double w = std::pow(q, 0.25) * num / den, w2 = w * w;
		const double x = std::sqrt((1 - w2 * k) * (1 - w2 / k)) / (1 + w2);
		a_[static_cast<size_t>(c - 1)] = (1 - x) / (1 + x);
	}
	Reset();
}

void HalfBand::Reset()
{
	x_.assign(a_.size(), 0.0);
	y_.assign(a_.size(), 0.0);
}

double HalfBand::Path(int first, double x)
{
	for (size_t i = static_cast<size_t>(first); i < a_.size(); i += 2)
	{
		const double y = (x - y_[i]) * a_[i] + x_[i];
		x_[i] = x;
		y_[i] = std::fabs(y) < 1e-30 ? 0.0 : y;
		x = y;
	}
	return x;
}

void HalfBand::Up(const double* in, double* out, int n)
{
	for (int i = 0; i < n; i++)
	{
		const double x = in[i];
		out[2 * i] = Path(0, x);
		out[2 * i + 1] = Path(1, x);
	}
}

void HalfBand::Down(const double* in, double* out, int n)
{
	for (int i = 0; i < n; i++)
		out[i] = 0.5 * (Path(0, in[2 * i + 1]) + Path(1, in[2 * i]));
}

// ---------- 처리 ----------
void VitalProcessor::Filter::Clean()
{
	if (std::fabs(z1) < 1e-30)
		z1 = 0;
	if (std::fabs(z2) < 1e-30)
		z2 = 0;
}

void VitalProcessor::Init(const VitalParams& in, double fs, int channels, const std::vector<std::pair<int, int>>& pairs)
{
	auto clamp = [](double v, double lo, double hi) { return (std::max)(lo, (std::min)(hi, v)); };
	p_ = in;
	p_.process = clamp(in.process, 0, 100) / 100;
	p_.bass = clamp(in.bass, -100, 100) / 100;
	p_.bassComp = clamp(in.bassComp, 0, 100) / 100;
	p_.midHi = clamp(in.midHi, 1000, 22000);
	p_.lcFreq = clamp(in.lcFreq, 2000, 20000);
	p_.lcGain = clamp(in.lcGain, 0, 100) / 100;
	p_.expander = clamp(in.expander, 0, 100) / 100;
	p_.harmonics = clamp(in.harmonics, 0, 100) / 100;
	p_.compDrive = clamp(in.compDrive, 0, 24);
	pairs_ = pairs;

	const bool tone = in.midHiOn != 0, bassOn = in.bassOn != 0;
	side_ = kSide * p_.process;
	const double rest = tone ? 1 - side_ : 1;   // 중역에 남는 크기
	if (!tone)
		side_ /= 1 - side_;                     // 중역은 그대로 두고 저음 모양만 같게
	tone_ = tone ? 1 : 0, dip_ = bassOn ? kDip : 0, lc_ = p_.lcGain * kLc;
	gain_ = std::pow(10.0, clamp(in.gainDb, -60, 30) / 20);

	size_t k = 1;
	while (k < std::size(kTune) - 1 && p_.midHi > kTune[k])
		k++;
	const double at = std::log(p_.midHi / kTune[k - 1]) / std::log(kTune[k] / kTune[k - 1]);
	Channel c;
	c.top.c = DesignTop(kTuneQ[k - 1] * std::pow(kTuneQ[k] / kTuneQ[k - 1], at), fs);
	c.high.c = c.top.c;                         // 1 − 거른 것 = 올라간 중고역 (배음을 만들 바탕)
	c.high.c.b0 = 1 - c.top.c.b0;
	c.high.c.b1 = c.top.c.a1 - c.top.c.b1;
	c.high.c.b2 = c.top.c.a2 - c.top.c.b2;
	c.band.c = Design2(FilterType::BandPass, kBass, kBassQ, fs);
	c.shelf.c = Design1(false, kShelf, fs);
	c.lc.c = Design2(FilterType::HighPass, p_.lcFreq, kLcQ, fs);

	// 저음: Bass 노브만큼 선반 + 57 Hz. 컴프레서는 그 가운데 원래 저음(중역과 같은 크기)보다 커진 만큼만 누름
	bassFixed_ = bassBoost_ = 0;
	if (bassOn && side_ > 0 && p_.bass != 0)
	{
		const double g = std::pow(std::fabs(p_.bass), kBassTaper) * (p_.bass > 0 ? kTight : kSoft), sign = p_.bass > 0 ? 1 : -1;
		const double add = side_ * g * (1 + kPeak) * std::abs(At(c.shelf.c, kBass, fs));
		const double extra = p_.bass > 0 ? add + side_ * kDip - 2 * rest : add - side_ * kDip;   // Tight 는 위상이 뒤집혀서 두 배부터 커짐
		const double part = clamp(extra / add, 0, 1);
		bassFixed_ = sign * g * (1 - part);
		bassBoost_ = sign * g * part;
	}
	bassRef_ = side_ / rest;                    // 컴프레서는 중역에 견준 크기로 봄 (뒤에서 음량을 맞추니까)
	attack_ = 1 - std::exp(-1 / (0.010 * fs));
	release_ = 1 - std::exp(-1 / (0.015 * fs));

	k1_ = p_.harmonics * 15;
	k2_ = p_.harmonics * 4;
	k3_ = p_.harmonics * 10;
	mix2_ = p_.expander * 0.5;
	wide_ = p_.expander * kWide;
	over_ = fs < 80000 ? 4 : fs < 170000 ? 2 : 1;
	c.dc1.c = Design1(true, 0.4 * p_.midHi, fs * over_);
	c.dc2.c = Design1(true, 20, fs * over_);
	for (HalfBand* h : {&c.up1a, &c.up2a, &c.up3a, &c.down1})
		h->Init(10, 0.03);
	for (HalfBand* h : {&c.up1b, &c.up2b, &c.up3b, &c.down2})
		h->Init(4, 0.14);
	ch_.assign(static_cast<size_t>(channels), c);
	boost_.resize(ch_.size());
	hiSig_.resize(ch_.size());
	lcSig_.resize(ch_.size());
	sideSig_.resize(ch_.size());
	env_ = 0;
}

void VitalProcessor::Reset()
{
	for (Channel& c : ch_)
	{
		for (Filter* f : {&c.top, &c.high, &c.band, &c.shelf, &c.lc, &c.dc1, &c.dc2})
			f->z1 = f->z2 = 0;
		for (HalfBand* h : {&c.up1a, &c.up1b, &c.up2a, &c.up2b, &c.up3a, &c.up3b, &c.down1, &c.down2})
			h->Reset();
	}
	env_ = 0;
}

void VitalProcessor::Process(double* const* x, int frames, bool linear)
{
	const bool comp = !linear && p_.bassComp > 0 && bassBoost_ != 0;
	const bool tube1 = !linear && k1_ > 0 && tone_ > 0 && side_ > 0, tube2 = !linear && k2_ > 0 && mix2_ > 0, coil = !linear && k3_ > 0 && lc_ > 0;
	const double threshold = -12 - 28 * p_.bassComp - p_.compDrive, knee = 10;
	const Tube t1{(std::max)(k1_, 1e-9)}, t2{(std::max)(k2_, 1e-9)};
	const Coil t3{(std::max)(k3_, 1e-9)};
	double a[kChunk * 4], b[kChunk * 4], e[kChunk * 4], s1[kChunk * 4], s2[kChunk * 4], s3[kChunk * 4];
	for (int at = 0; at < frames; at += kChunk)
	{
		const int n = (std::min)(static_cast<int>(kChunk), frames - at);
		for (size_t k = 0; k < ch_.size(); k++)
		{
			Channel& c = ch_[k];
			double* d = x[k] + at;
			for (int i = 0; i < n; i++)
			{
				const double in = d[i];
				const double lc = lc_ * c.lc.Run(in), band = c.band.Run(in), bass = c.shelf.Run(in + kPeak * band);
				d[i] = in + lc;
				hiSig_[k][static_cast<size_t>(i)] = side_ * c.high.Run(in);
				lcSig_[k][static_cast<size_t>(i)] = lc;
				sideSig_[k][static_cast<size_t>(i)] = tone_ * in + dip_ * band + bassFixed_ * bass;
				boost_[k][static_cast<size_t>(i)] = bassBoost_ * bass;
			}
			for (Filter* f : {&c.high, &c.band, &c.shelf, &c.lc})
				f->Clean();
		}
		// 저음 컴프레서: 더한 저음만, 채널 묶음이 같이 움직임 (좌우가 흔들리지 않게)
		for (int i = 0; i < n; i++)
		{
			double g = 1;
			if (comp)
			{
				double peak = 0;
				for (auto& s : boost_)
					peak = (std::max)(peak, std::fabs(s[static_cast<size_t>(i)]));
				peak *= bassRef_;
				env_ += (peak > env_ ? attack_ : release_) * (peak - env_);
				const double over = 20 * std::log10(env_ + 1e-9) - threshold;
				if (over > -knee / 2)
				{
					const double o = over < knee / 2 ? (over + knee / 2) * (over + knee / 2) / (2 * knee) : over;
					g = std::pow(10.0, -p_.bassComp * o / 20);
				}
			}
			for (size_t k = 0; k < ch_.size(); k++)
			{
				const double s = sideSig_[k][static_cast<size_t>(i)] + g * boost_[k][static_cast<size_t>(i)];
				x[k][at + i] -= side_ * (tone_ > 0 ? ch_[k].top.Run(s) : s);
			}
		}
		for (Channel& c : ch_)
			c.top.Clean();
		// 배음: 중고역(Mid-Hi Tune 으로 올라간 소리)과 전체(Stereo Expander)의 진공관, LC-EQ 의 코일
		if (tube1 || tube2 || coil)
			for (size_t k = 0; k < ch_.size(); k++)
			{
				Channel& c = ch_[k];
				double* d = x[k] + at;
				const double* h = hiSig_[k].data();
				const int m = n * over_;
				const double *u1 = h, *u2 = d, *u3 = lcSig_[k].data();
				if (over_ >= 2)
				{
					c.up1a.Up(h, a, n);
					c.up2a.Up(d, b, n);
					c.up3a.Up(u3, e, n);
					u1 = a, u2 = b, u3 = e;
				}
				if (over_ >= 4)
				{
					c.up1b.Up(a, s1, 2 * n);
					c.up2b.Up(b, s2, 2 * n);
					c.up3b.Up(e, s3, 2 * n);
					u1 = s1, u2 = s2, u3 = s3;
				}
				double sum[kChunk * 4];
				for (int i = 0; i < m; i++)
					sum[i] = (tube1 ? c.dc1.Run(t1.Added(u1[i])) : 0) + (tube2 ? c.dc2.Run(mix2_ * t2.Added(u2[i])) : 0) + (coil ? t3.Added(u3[i]) : 0);
				if (over_ >= 4)
				{
					c.down2.Down(sum, a, 2 * n);
					c.down1.Down(a, b, n);
				}
				else if (over_ >= 2)
					c.down1.Down(sum, b, n);
				else
					std::copy(sum, sum + n, b);
				for (int i = 0; i < n; i++)
					d[i] += b[i];
				c.dc1.Clean();
				c.dc2.Clean();
			}
		if (wide_ > 0)
			for (const auto& pr : pairs_)   // 좌우가 다른 만큼을 반대쪽에 뒤집어서 (합 = 그대로라 모노 호환)
			{
				double *l = x[pr.first] + at, *r = x[pr.second] + at;
				for (int i = 0; i < n; i++)
				{
					const double s = wide_ * (l[i] - r[i]);
					l[i] += s;
					r[i] -= s;
				}
			}
		if (gain_ != 1)
			for (size_t k = 0; k < ch_.size(); k++)
				for (int i = 0; i < n; i++)
					x[k][at + i] *= gain_;
	}
}
}  // namespace ddk
