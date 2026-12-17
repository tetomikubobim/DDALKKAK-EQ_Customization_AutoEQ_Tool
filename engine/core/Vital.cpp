#include "Vital.h"

#include <algorithm>
#include <cmath>
#include <complex>

namespace ddk
{
namespace
{
const double kPi = 3.14159265358979323846;
// 매뉴얼 그래프(Process 최대)에 맞춘 값
const double kD1 = 0.294, kF1 = 36.7, kQ1 = 0.804;      // 50 Hz 위를 3 dB 내림
const double kD2 = 0.271, kF2 = 2300;                   // 중역을 조금 더
const double kHi = 1.123, kHiQ = 0.291;                 // Mid-Hi Tune 위를 올림 (아래는 위상이 뒤집혀 중역이 더 깎임)
const double kTopFrom = 8000, kTopF = 1.739, kTopQ = 1.417;   // Mid-Hi Tune 이 8 kHz 를 넘으면 주파수 · Q 가 더 빨리 커짐 (끝에서 16 kHz 근처가 깊게 파임)
// 저음: 선반(저음 조절 · 특허의 3) → 50 Hz 밴드패스(6). Soft 다섯 줄 · Tight 네 줄에 한꺼번에 맞춤
const double kSoftF = 52.9, kSoftQ = 0.69, kSoftLp = 87.7, kSoftDb = 21.4, kSoftDirect = 0.356;
const double kTightF = 51.6, kTightQ = 0.85, kTightLp = 486, kTightDb = 14.6;
const double kTightMid = 5.07, kTightMidAt = 0.2;       // Tight 에서 200~700 Hz 가 덜 깎이는 만큼 (세기 20% 부터 다 들어감)
const double kLc = 1.5, kLcQ = 1.0;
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

// 작은 소리에서 기울기 1 인 비대칭 tanh 에서 원래 신호를 뺀 것 = 새로 생긴 배음 (+ 큰 소리에서 눌린 만큼)
struct Tube
{
	double k, off = std::tanh(kBias), norm = 1 - off * off;
	double Added(double x) const { return (std::tanh(k * x + kBias) - off) / (norm * k) - x; }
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
	pairs_ = pairs;

	const double P = p_.process, tone = in.midHiOn != 0 ? P : 0;
	d1_ = tone * kD1, d2_ = tone * kD2, hi_ = tone * kHi, lc_ = p_.lcGain * kLc;
	gain_ = std::pow(10.0, clamp(in.gainDb, -60, 30) / 20);
	// 노브 눈금(올리기 시작하는 곳) → 필터 주파수 · Q. 아주 높은 주파수는 디지털 필터가 눌리므로 16 kHz 에서 맞춤
	const double top = (std::max)(p_.midHi / kTopFrom, 1.0), fr = 16000;
	double fm = 1100 * std::pow((std::min)(p_.midHi, kTopFrom) / 1000, 0.8) * std::pow(top, kTopF);
	if (fm > fr)
		fm = fs / kPi * std::atan(std::tan(kPi * fr / fs) * fm / fr);
	const bool tight = p_.bass > 0;
	const double f0 = tight ? kTightF : kSoftF;
	Channel c;
	c.low.c = Design2(FilterType::HighPass, kF1, kQ1, fs);
	c.slope.c = Design1(true, kF2, fs);
	c.high.c = Design2(FilterType::HighPass, fm, kHiQ * std::pow(top, kTopQ), fs);
	c.bassBp.c = Design2(FilterType::BandPass, f0, tight ? kTightQ : kSoftQ, fs);
	c.bassLp.c = Design1(false, tight ? kTightLp : kSoftLp, fs);
	if (!tight)   // 저역통과에 원래 신호를 조금 섞으면 저음 선반
	{
		c.bassLp.c.b0 += kSoftDirect;
		c.bassLp.c.b1 += kSoftDirect * c.bassLp.c.a1;
	}
	c.lc.c = Design2(FilterType::HighPass, p_.lcFreq, kLcQ, fs);

	// 저음: 가운데 주파수에서 지금 크기 L 을 목표 dB 만큼. Tight 는 거기에 위상 반 바퀴 (밴드패스를 2L 빼면 크기는 그대로 올패스)
	const double g = P * std::fabs(p_.bass);
	bassDirect_ = bassFixed_ = bassBoost_ = 0;
	if (g > 0)
	{
		const double L = std::abs(1.0 - d1_ * At(c.low.c, f0, fs) - d2_ * At(c.slope.c, f0, fs) + hi_ * At(c.high.c, f0, fs));
		const double extra = L * (std::pow(10.0, g * (tight ? kTightDb : kSoftDb) / 20) - 1);
		const double mid = tight ? kTightMid * (std::min)(1.0, g / kTightMidAt) : 0;
		bassDirect_ = tight ? mid - 2 * L : 0;
		bassFixed_ = -mid;
		bassBoost_ = tight ? -extra : extra;
	}
	attack_ = 1 - std::exp(-1 / (0.010 * fs));
	release_ = 1 - std::exp(-1 / (0.200 * fs));

	k1_ = p_.harmonics * 10;
	k2_ = p_.harmonics * 4;
	mix2_ = p_.expander * 0.5;
	wide_ = p_.expander * 0.5;
	over_ = fs < 80000 ? 4 : fs < 170000 ? 2 : 1;
	c.dc1.c = Design1(true, 0.5 * fm, fs * over_);
	c.dc2.c = Design1(true, 20, fs * over_);
	for (HalfBand* h : {&c.up1a, &c.up2a, &c.down1})
		h->Init(10, 0.03);
	for (HalfBand* h : {&c.up1b, &c.up2b, &c.down2})
		h->Init(4, 0.14);
	ch_.assign(static_cast<size_t>(channels), c);
	boost_.resize(ch_.size());
	hiSig_.resize(ch_.size());
	env_ = 0;
}

void VitalProcessor::Reset()
{
	for (Channel& c : ch_)
	{
		for (Filter* f : {&c.low, &c.slope, &c.high, &c.bassBp, &c.bassLp, &c.lc, &c.dc1, &c.dc2})
			f->z1 = f->z2 = 0;
		for (HalfBand* h : {&c.up1a, &c.up1b, &c.up2a, &c.up2b, &c.down1, &c.down2})
			h->Reset();
	}
	env_ = 0;
}

void VitalProcessor::Process(double* const* x, int frames, bool linear)
{
	const bool comp = !linear && p_.bassComp > 0 && bassBoost_ != 0;
	const bool tube1 = !linear && k1_ > 0 && hi_ > 0, tube2 = !linear && k2_ > 0 && mix2_ > 0;
	const double threshold = -12 - 28 * p_.bassComp, knee = 10;
	const Tube t1{(std::max)(k1_, 1e-9)}, t2{(std::max)(k2_, 1e-9)};
	double a[kChunk * 4], b[kChunk * 4], s1[kChunk * 4], s2[kChunk * 4];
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
				const double hi = hi_ * c.high.Run(in);
				const double band = c.bassBp.Run(in), bass = c.bassLp.Run(band);
				d[i] = in - d1_ * c.low.Run(in) - d2_ * c.slope.Run(in) + hi + lc_ * c.lc.Run(in) + bassDirect_ * band + bassFixed_ * bass;
				hiSig_[k][static_cast<size_t>(i)] = hi;
				boost_[k][static_cast<size_t>(i)] = bassBoost_ * bass;
			}
			for (Filter* f : {&c.low, &c.slope, &c.high, &c.bassBp, &c.bassLp, &c.lc})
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
				env_ += (peak > env_ ? attack_ : release_) * (peak - env_);
				const double over = 20 * std::log10(env_ + 1e-9) - threshold;
				if (over > -knee / 2)
				{
					const double o = over < knee / 2 ? (over + knee / 2) * (over + knee / 2) / (2 * knee) : over;
					g = std::pow(10.0, -p_.bassComp * o / 20);
				}
			}
			for (size_t k = 0; k < ch_.size(); k++)
				x[k][at + i] += g * boost_[k][static_cast<size_t>(i)];
		}
		// 배음: 중고역(Mid-Hi Tune 이 올린 소리)과 전체(Stereo Expander)의 진공관
		if (tube1 || tube2)
			for (size_t k = 0; k < ch_.size(); k++)
			{
				Channel& c = ch_[k];
				double* d = x[k] + at;
				const double* h = hiSig_[k].data();
				const int m = n * over_;
				const double *u1 = h, *u2 = d;
				if (over_ >= 2)
				{
					c.up1a.Up(h, a, n);
					c.up2a.Up(d, b, n);
					u1 = a, u2 = b;
				}
				if (over_ >= 4)
				{
					c.up1b.Up(a, s1, 2 * n);
					c.up2b.Up(b, s2, 2 * n);
					u1 = s1, u2 = s2;
				}
				double sum[kChunk * 4];
				for (int i = 0; i < m; i++)
					sum[i] = (tube1 ? c.dc1.Run(t1.Added(u1[i])) : 0) + (tube2 ? c.dc2.Run(mix2_ * t2.Added(u2[i])) : 0);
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
