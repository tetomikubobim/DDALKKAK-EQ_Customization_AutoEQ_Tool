#include "Vital.h"
#include "VitalTables.h"

#include <algorithm>
#include <cmath>
#include <complex>
#include <functional>
#include <iterator>

namespace ddk
{
using namespace vital;
namespace
{
const double kPi = 3.14159265358979323846;
using Cx = std::complex<double>;
using Row = std::vector<double>;
using Bank = VitalProcessor::Bank;

const double kRate = 192000;                            // 원본(플러그인판)이 안에서 계산하는 샘플레이트. LC-EQ 만 절반
const double kTopPole = 3.3047;                         // P 의 실수극 (10 kHz)
const double kFlatLow = 0.48073, kFlat = 1070;          // Bass 를 껐을 때의 V: 아래가 평평함
const double kSoftDry = 0.9775;                         // 저음을 나눴을 때 앞 단을 그냥 지나가는 원음 (원본대로 0.2 dB 작음)
// Bass Comp: V 의 저음을 좌우 더해 152 Hz 아래로 들음 → 문턱을 넘은 만큼 × 노브 값이 다이오드로 축전기를 채우고 (옆 축전기와 주고받으며) 천천히 샘 (1/초)
// 저항 = v / (1 − v). 원본은 64칸(0 ~ 63)으로 끊어 내림 → 평균 반 칸 낮춘 매끄러운 값
const double kHear = 37.673, kEar = 151.8, kThreshold = 0.9719;
const double kRise = 36.15, kShare = 10.51, kShareBack = 10.02, kLeak = 12.149, kLeakMore = 1.887;
const double kHalfStep = 1.0 / 128, kMost = 63.0 / 64;
// 배음 = 나가는 소리의 제곱 · 세제곱 계수: 늘 있는 것 + Process 와 Bass 노브(Soft, Tight)만큼 + Expander 만큼
const double kEven = 0.0012, kEvenSoft = 0.00351, kEvenTight = 0.005046, kEvenWide = 0.00064, kOdd = 0.00018, kOddSoft = 0.038, kOddTight = 0.01448;
const double kRound = 5175.9, kRoundWidth = 0.444;      // 배음은 Bass 노브만큼 5.2 kHz 근처가 조금 줄어듦

double Clamp(double v, double lo, double hi) { return (std::max)(lo, (std::min)(hi, v)); }

// 표 두 줄 사이 (at: 줄 번호, 소수)
template <size_t N, size_t M>
Row Mix(const double (&t)[N][M], double at)
{
	const size_t i = (std::min)(static_cast<size_t>(at), N - 2);
	Row r(M);
	for (size_t k = 0; k < M; k++)
		r[k] = t[i][k] + (t[i + 1][k] - t[i][k]) * (at - static_cast<double>(i));
	return r;
}

// 노브 0~1 → 곡선 값 (0 에서 1 까지 같은 간격)
template <size_t N>
double Curve(const double (&y)[N], double v)
{
	const double at = v * (N - 1);
	const size_t i = (std::min)(static_cast<size_t>(at), N - 2);
	return y[i] + (y[i + 1] - y[i]) * (at - static_cast<double>(i));
}

// 커지는 표에서 v 의 자리 (줄 번호, 소수). 밖은 끝. 같은 값이 둘이면 (거기서 표가 갈라짐) 뒤쪽
template <size_t N>
double Find(const double (&x)[N], double v)
{
	if (v < x[0])
		return 0;
	for (size_t i = 1; i < N; i++)
		if (v < x[i])
			return static_cast<double>(i - 1) + (v - x[i - 1]) / (x[i] - x[i - 1]);
	return N - 1;
}

// 원본 안에서의 s (Hz 단위, 쌍선형)
Cx At(double f, double rate = kRate) { return Cx(0, rate / kPi * std::tan(kPi * f / rate)); }

// ---------- 저음 V: 응답과 극 (Hz) ----------
struct Low
{
	std::function<Cx(Cx)> at;
	std::vector<Cx> poles;
};

// 극 아홉 개의 부분분수 + 상수: Bass Comp 를 안 쓸 때의 저음과 앞 단의 저음
Low Summed(const Row& r, double dc)
{
	Low v;
	for (auto& p : kPoles)
		v.poles.emplace_back(p[0], p[1]);
	v.at = [r, dc, p = v.poles](Cx s) {
		Cx y = dc;
		for (size_t k = 0; k < p.size(); k++)
			if (p[k].imag() == 0)
				y += r[k] / (s - p[k]);
			else       // 켤레 쌍은 두 줄: 실수 몫, 허수 몫
			{
				const Cx a = 1.0 / (s - p[k]), b = 1.0 / (s - std::conj(p[k]));
				y += r[k] * (a + b) + r[k + 1] * Cx(0, 1) * (a - b);
				k++;
			}
		return y;
	};
	return v;
}

// Bass Comp 를 쓸 때의 저음 = 닫힌 저음 + 저항 뒤 · 저항 앞 / (저항이 보는 임피던스 + 저항). kBass 한 줄에 넷이 차례로 있음:
//   낮은 극 쌍 (s² + a·s + b) | 임피던스 5 | 저항 앞 5 | 저항 뒤 7 | 닫힌 저음 7.   5 = 상수 · 낮은 쌍 둘 · 높은 극 둘, 7 = 거기에 52 Hz 공진 둘
const size_t kLoadAt = 2, kInAt = 7, kOutAt = 12, kShutAt = 19;

Low Shut(const Row& bass)
{
	Low v;
	v.at = [c = Row(bass.begin() + kShutAt, bass.end()), a = bass[0], b = bass[1]](Cx s) {
		return c[0] + (c[1] * s + c[2]) / (s * s + a * s + b) + c[3] / (s + kHigh[0]) + c[4] / (s + kHigh[1]) + (c[5] * s + c[6]) / (s * s + kRing[0] * s + kRing[1]);
	};
	for (const double* q : {bass.data(), kRing})
	{
		const Cx d = std::sqrt(Cx(q[0] * q[0] / 4 - q[1]));
		v.poles.push_back(-q[0] / 2 + d), v.poles.push_back(-q[0] / 2 - d);
	}
	v.poles.push_back(-kHigh[0]), v.poles.push_back(-kHigh[1]);
	return v;
}

Low Flat()
{
	return {[](Cx s) { return kOpenDc + (kFlatLow - kOpenDc) * kFlat / (s + kFlat); }, {-kFlat}};
}

// (n2·s² + n1·s + n0) / (d2·s² + d1·s + d0) 를 쌍선형으로 (s 는 Hz)
BiquadCoeffs Bilinear(double n2, double n1, double n0, double d2, double d1, double d0, double fs)
{
	const double g = fs / kPi, a = d2 * g * g + d1 * g + d0;
	BiquadCoeffs c;
	c.b0 = (n2 * g * g + n1 * g + n0) / a, c.b1 = 2 * (n0 - n2 * g * g) / a, c.b2 = (n2 * g * g - n1 * g + n0) / a;
	c.a1 = 2 * (d0 - d2 * g * g) / a, c.a2 = (d2 * g * g - d1 * g + d0) / a;
	return c;
}

// 저음 회로의 한 부분을 필터로
Bank Part(const Row& bass, size_t at, bool ring, double fs)
{
	const double* c = bass.data() + at;
	Bank b;
	b.tap[0] = c[0];
	b.sec = {Bilinear(0, c[1], c[2], 1, bass[0], bass[1], fs), Bilinear(0, c[3] + c[4], c[3] * kHigh[1] + c[4] * kHigh[0], 1, kHigh[0] + kHigh[1], kHigh[0] * kHigh[1], fs)};
	if (ring)
		b.sec.push_back(Bilinear(0, c[5], c[6], 1, kRing[0], kRing[1], fs));
	return b;
}

// ---------- 응답 → 디지털 필터 ----------
// 원본의 극(Hz) → z. 켤레는 위쪽만, 나이퀴스트를 살짝 넘는 것은 조금 안으로, 한참 넘거나 금방 사라지는 것은 버림
void AddPole(std::vector<Cx>& to, Cx p, double rate, double fs)
{
	if (p.imag() < 0)
		return;
	const Cx w = std::log((1.0 + kPi * p / rate) / (1.0 - kPi * p / rate)) * (rate / fs);
	double r = std::exp(w.real()), t = w.imag();
	if (r < 0.1 || t > 1.3 * kPi)
		return;
	if (t > 0.97 * kPi)
		r = (std::min)(r, 0.95), t = 0.97 * kPi;
	to.push_back(t > 0 ? std::polar(r, t) : Cx(r));
}

void AddPair(std::vector<Cx>& to, double a1, double a0, double unit, double rate, double fs)     // s² + a1·s + a0
{
	const Cx q = std::sqrt(Cx(a1 * a1 / 4 - a0));
	AddPole(to, (-a1 / 2 + q) * unit, rate, fs);
	if (q.imag() == 0)
		AddPole(to, (-a1 / 2 - q) * unit, rate, fs);
}

// 극은 정해 두고 나머지(탭 셋 · 극마다의 몫)를 가중 최소제곱으로 (QR). 쌍선형 변환과 달리 나이퀴스트 가까이까지 맞음.
// 귀에는 크기만 같으면 되므로 아주 작은 지연(12 µs 까지)을 같이 풀고, 그다음 위상은 맞춘 필터의 것을 따라가며 크기만 다시 맞춤.
// phase: 비어 있으면 그렇게 어긋난 위상을 적어 줌, 차 있으면 그대로 따라감 (서로 더할 필터끼리).  knee: 이 위는 덜 중요
Bank Fit(const std::function<Cx(double)>& want, std::vector<Cx> poles, double fs, std::vector<Cx>& phase, double knee = 1e9)
{
	if (fs < 60000)
		poles.push_back(-0.5), poles.push_back(-0.85), poles.push_back(std::polar(0.8, 2.9));
	std::stable_partition(poles.begin(), poles.end(), [](const Cx& p) { return p.imag() != 0; });
	const size_t m = 140;
	const double top = (std::min)(20300.0, 0.46 * fs), hi = 0.499 * fs, from = (std::min)(5000.0, 0.25 * fs);
	size_t n = 3;
	for (const Cx& p : poles)
		n += p.imag() != 0 ? 2 : 1;
	std::vector<Row> q(n, Row(2 * m)), r(n, Row(n));
	Row y(2 * m), slide(2 * m), v(n), w(m), turn(m);
	std::vector<Cx> h(m);
	for (size_t i = 0; i < m; i++)
	{
		const double f = i < 100 ? 3 * std::pow(hi / 3, static_cast<double>(i) / 99) : from + ((std::min)(hi, 24000.0) - from) * static_cast<double>(i - 100) / 39;
		h[i] = want(f), turn[i] = 2 * kPi * f * 1e-6;
		w[i] = (f <= top ? 1 : 0.02) / (std::abs(h[i]) + 0.03) / (1 + f / knee);
		const Cx z = std::polar(1.0, -2 * kPi * f / fs);
		size_t k = 0;
		auto put = [&](Cx c) { q[k][i] = w[i] * c.real(), q[k][m + i] = w[i] * c.imag(), k++; };
		put(1), put(z), put(z * z);
		for (const Cx& p : poles)
		{
			const Cx a = 1.0 / (1.0 - p * z), b = 1.0 / (1.0 - std::conj(p) * z);
			if (p.imag() != 0)
				put(a + b), put(Cx(0, 1) * (a - b));
			else
				put(a);
		}
	}
	auto dot = [&](const Row& a, const Row& b) { double s = 0; for (size_t i = 0; i < 2 * m; i++) s += a[i] * b[i]; return s; };
	auto off = [&](Row& a, const Row& b, double s) { for (size_t i = 0; i < 2 * m; i++) a[i] -= s * b[i]; };
	Row size(n);
	for (size_t k = 0; k < n; k++)
		size[k] = std::sqrt(dot(q[k], q[k]));
	for (size_t k = 0; k < n; k++)
	{
		r[k][k] = std::sqrt(dot(q[k], q[k]));
		const bool same = r[k][k] < 1e-9 * size[k];              // 앞의 것들과 겹치는 극 (샘플레이트가 아주 낮을 때) → 안 씀
		for (double& c : q[k])
			c = same ? 0 : c / r[k][k];
		if (same)
			r[k][k] = 1;
		for (size_t j = k + 1; j < n; j++)
			off(q[j], q[k], r[k][j] = dot(q[k], q[j]));
	}
	const bool first = phase.empty();
	double late = 0;                                              // µs
	for (int pass = first ? 0 : 3; pass < 4; pass++)
	{
		for (size_t i = 0; i < m; i++)
		{
			const Cx c = w[i] * h[i] * (first ? std::polar(1.0, turn[i] * late) : phase[i]), d = c * Cx(0, turn[i]);
			y[i] = c.real(), y[m + i] = c.imag(), slide[i] = d.real(), slide[m + i] = d.imag();
		}
		for (size_t k = 0; k < n; k++)
			off(y, q[k], v[k] = dot(q[k], y)), off(slide, q[k], dot(q[k], slide));
		if (pass < 3)
			late = Clamp(late - dot(slide, y) / (dot(slide, slide) + 1e-12), -12, 12);
	}
	for (int pass = 0; first && pass < 12; pass++)
	{
		std::fill(y.begin(), y.end(), 0.0);
		for (size_t k = 0; k < n; k++)
			off(y, q[k], -v[k]);
		phase.resize(m);
		for (size_t i = 0; i < m; i++)
		{
			const Cx is = Cx(y[i], y[m + i]) / (std::hypot(y[i], y[m + i]) + 1e-30);
			y[i] = w[i] * std::abs(h[i]) * is.real(), y[m + i] = w[i] * std::abs(h[i]) * is.imag();
			phase[i] = is * std::conj(h[i]) / (std::abs(h[i]) + 1e-30);
		}
		for (size_t k = 0; k < n; k++)
			v[k] = dot(q[k], y);
	}
	for (size_t k = n; k-- > 0;)
	{
		for (size_t j = k + 1; j < n; j++)
			v[k] -= r[k][j] * v[j];
		v[k] /= r[k][k];
	}
	Bank b;
	b.tap = {v[0], v[1], v[2]};
	size_t k = 3;
	for (size_t i = 0; i < poles.size(); i++)
	{
		BiquadCoeffs c;
		const Cx p = poles[i];
		if (p.imag() != 0)
		{
			c.b0 = 2 * v[k], c.b1 = -2 * (v[k] * p.real() + v[k + 1] * p.imag()), c.a1 = -2 * p.real(), c.a2 = std::norm(p);
			k += 2;
		}
		else       // 실수극은 둘씩 묶음
		{
			const bool two = i + 1 < poles.size();
			const double p1 = p.real(), p2 = two ? poles[i + 1].real() : 0, v1 = v[k], v2 = two ? v[k + 1] : 0;
			c.b0 = v1 + v2, c.b1 = -(v1 * p2 + v2 * p1), c.a1 = -(p1 + p2), c.a2 = p1 * p2;
			k += 2, i++;
		}
		b.sec.push_back(c);
	}
	return b;
}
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

// ---------- 필터 ----------
void VitalProcessor::Filter::Clean()
{
	if (std::fabs(z1) < 1e-30)
		z1 = 0;
	if (std::fabs(z2) < 1e-30)
		z2 = 0;
}

void VitalProcessor::Memory::Fit(const Bank& b)
{
	z.assign(b.sec.size() * 2, 0.0);
	x1 = x2 = 0;
}

void VitalProcessor::Memory::Reset()
{
	std::fill(z.begin(), z.end(), 0.0);
	x1 = x2 = 0;
}

void VitalProcessor::Memory::Clean()
{
	for (double& v : z)
		if (std::fabs(v) < 1e-30)
			v = 0;
}

void VitalProcessor::Memory::Run(const Bank& b, const double* in, double* out, int n)
{
	for (int i = 0; i < n; i++)
	{
		const double x = in[i];
		out[i] = b.tap[0] * x + b.tap[1] * x1 + b.tap[2] * x2;
		x2 = x1, x1 = x;
	}
	double* s = z.data();
	for (const BiquadCoeffs& c : b.sec)
	{
		double z1 = s[0], z2 = s[1];
		for (int i = 0; i < n; i++)
		{
			const double x = in[i], y = c.b0 * x + z1;
			z1 = c.b1 * x - c.a1 * y + z2;
			z2 = c.b2 * x - c.a2 * y;
			out[i] += y;
		}
		s[0] = z1, s[1] = z2, s += 2;
	}
	Clean();
}

double VitalProcessor::Memory::Peek() const
{
	double y = 0;
	for (size_t k = 0; k < z.size(); k += 2)
		y += z[k];
	return y;
}

void VitalProcessor::Memory::Push(const Bank& b, double in)
{
	double* s = z.data();
	for (const BiquadCoeffs& c : b.sec)
	{
		const double y = c.b0 * in + s[0];
		s[0] = c.b1 * in - c.a1 * y + s[1];
		s[1] = c.b2 * in - c.a2 * y;
		s += 2;
	}
}

// ---------- 처리 ----------
void VitalProcessor::Init(const VitalParams& in, double fs, int channels, const std::vector<std::pair<int, int>>& pairs)
{
	const double knob = Clamp(in.bass, -100, 100) / 100, press = Clamp(in.bassComp, 0, 100) / 100, soft = Clamp(in.soft, 0, 100) / 100;
	const double expander = Clamp(in.expander, 0, 100) / 100, much = Clamp(in.process, 0, 100) / 100, drive = std::pow(10.0, Clamp(in.drive, -40, 12) / 20);
	const bool bassOn = in.bassOn != 0, tone = in.midHiOn != 0;
	pairs_ = pairs;
	gain_ = std::pow(10.0, Clamp(in.gainDb, -60, 30) / 20);
	wide_ = Curve(kWide, expander);
	split_ = in.split != 0 && bassOn;
	const double rear = split_ ? 1 : drive;                        // 나눴으면 Drive 는 앞 단에만
	const double process = tone || bassOn ? rear * Curve(kProcess, much) : 0, dip = tone ? Curve(kDip, much) : 0, lcGain = rear * Curve(kLcKnob, Clamp(in.lcGain, 0, 100) / 100);
	on_ = process > 0 || lcGain > 0;

	// Mid-Hi Tune: 노브(Hz)의 자리는 로그로. 표는 22 kHz 부터
	const size_t last = std::size(kTune) - 1;
	double tune[std::size(kTune)];
	std::transform(std::begin(kTune), std::end(kTune), tune, [](double f) { return std::log(f); });
	const Row mid = Mix(kMid, (1 - Find(tune, std::log(Clamp(in.midHi, 1000, 22000))) / static_cast<double>(last)) * (std::size(kMid) - 1));
	auto topOf = [&mid](Cx s) { const Cx x = s / 1e4; return mid[1] / (x * x + mid[0] * x + mid[1]); };                                    // T
	auto highOf = [&mid](Cx s) { const Cx x = s / 1e4; return (((mid[4] * x + mid[5]) * x + mid[6]) * x + mid[7]) / ((x * x + mid[2] * x + mid[3]) * (x + kTopPole)); };   // P
	// LC-EQ: 표는 원본 노브의 범위(2.4 ~ 3.4 kHz)만. 밖은 끝 모양을 그대로 옮김
	const double hz = Clamp(in.lcFreq, 2000, 20000), shift = hz / Clamp(hz, kLcHz[0], kLcHz[std::size(kLcHz) - 1]);
	const Row lc = Mix(kLc, Find(kLcHz, hz));
	auto lcOf = [&lc, shift](double f) { const Cx s = At(f, kRate / 2) / shift; return lc[0] * s * s * (s + lc[1]) / ((s + lc[5]) * (s * s + lc[2] * s + lc[3]) * (1.0 + s / lc[4])); };

	std::vector<Cx> phase;                                         // 컴프레서가 있을 때 저항을 지나온 저음과 더하는 짝 (아래 shut_ · tail_)
	auto design = [&](const Low& low) {
		std::vector<Cx> p;
		if (process > 0)
		{
			if (tone)
			{
				AddPair(p, mid[0], mid[1], 1e4, kRate, fs);
				if (std::fabs(mid[2] - mid[0]) > 1e-9)               // P 와 T 의 극이 같은 자리도 있음
					AddPair(p, mid[2], mid[3], 1e4, kRate, fs);
				AddPole(p, -kTopPole * 1e4, kRate, fs);
			}
			else
				AddPole(p, -kFlat, kRate, fs);
			for (const Cx& q : low.poles)
				AddPole(p, q, kRate, fs);
		}
		if (lcGain > 0)
			AddPole(p, -lc[5] * shift, kRate / 2, fs), AddPair(p, lc[2] * shift, lc[3] * shift * shift, 1, kRate / 2, fs);
		return Fit([&](double f) {
			const Cx s = At((std::min)(f, 90000.0)), x = At((std::min)(f, 24000.0)) / 1e4;
			Cx y = (1.0 + dip * (1.0 + 0.19298 * x - 0.10565 * x * x)) * (1.0 + (lcGain > 0 ? lcGain * lcOf((std::min)(f, 24000.0)) : 0));
			if (process > 0)
				y += process * (tone ? highOf(s) - topOf(s) * low.at(s) : Flat().at(s) - low.at(s));
			return y;
		}, p, fs, phase);
	};

	Channel c;
	c.rumble.c = Bilinear(1, 0, 0, 1, 3 / 0.58, 9, fs);            // 입력단의 3 Hz 고역통과
	if (split_)
	{
		const Low low = Summed(Mix(kSoft, Find(kSoftAt, soft)), kSoftDc);
		std::vector<Cx> p, alone;
		AddPair(p, kSoftTop[0], kSoftTop[1], 1e4, kRate, fs), AddPair(p, kSoftTop[2], kSoftTop[3], 1e4, kRate, fs);
		for (const Cx& q : low.poles)
			AddPole(p, q, kRate, fs);
		soft_ = Fit([&](double f) {
			const Cx s = At((std::min)(f, 90000.0)), x = s / 1e4;
			const Cx high = (kSoftTop[4] * x * x + kSoftTop[5] * x + kSoftTop[6]) / (x * x + kSoftTop[2] * x + kSoftTop[3]), t = kSoftTop[1] / (x * x + kSoftTop[0] * x + kSoftTop[1]);
			return kSoftDry * (1 - drive) + drive * (high - t * low.at(s));
		}, p, fs, alone);
		c.soft.Fit(soft_);
	}
	if (on_)
	{
		open_ = design(bassOn ? Summed(Mix(kOpen, Find(kOpenAt, 0.5 + knob / 2)), kOpenDc) : Flat());
		c.open.Fit(open_);
	}
	comp_ = press > 0 && process > 0 && bassOn;
	if (comp_)
	{
		const Row bass = Mix(kBass, Find(kBassAt, 0.5 + knob / 2));
		shut_ = design(Shut(bass));
		in_ = Part(bass, kInAt, false, fs), load_ = Part(bass, kLoadAt, false, fs), out_ = Part(bass, kOutAt, true, fs), heard_ = Part(bass, kShutAt, true, fs);
		auto now = [](const Bank& b) { double v = b.tap[0]; for (const BiquadCoeffs& k : b.sec) v += k.b0; return v; };
		loadNow_ = now(load_), outNow_ = now(out_);
		std::vector<Cx> p;
		if (tone)
			AddPair(p, mid[0], mid[1], 1e4, kRate, fs);
		tail_ = Fit([&](double f) { return -process * (tone ? topOf(At((std::min)(f, 90000.0))) : 1.0); }, p, fs, phase, 200);
		ear_.c = Bilinear(0, 0, kEar * kEar, 1, 2 * kEar, kEar * kEar, fs);
		hear_ = kHear * rear * 2 / (std::max)(1, channels);         // 양쪽이 같은 소리일 때 두 배로 들음
		// 노브 값: 열 배씩 커지는 곡선이라 눈금 사이는 로그로
		const double at = press * (std::size(kComp) - 1);
		const size_t i = (std::min)(static_cast<size_t>(at), std::size(kComp) - 2);
		comp1_ = i ? kComp[i] * std::pow(kComp[i + 1] / kComp[i], at - static_cast<double>(i)) : kComp[1] * at;
		leak_ = kLeak + kLeakMore * comp1_;
		step_ = 1 / fs;
		c.shut.Fit(shut_), c.in.Fit(in_), c.load.Fit(load_), c.out.Fit(out_), c.tail.Fit(tail_), heardMem_.Fit(heard_);
	}
	// 배음: 나가는 소리의 제곱 · 세제곱을 5.2 kHz 근처를 조금 줄이는 필터에 통과시켜 더함
	const double at = split_ ? Clamp(2 * knob - 1 - soft, -1, 1) : bassOn ? knob : 0, by = std::fabs(at);
	warm_ = in.harmonics > 0 && (on_ || wide_ > 0 || split_);       // 걸리는 게 없으면 원음 그대로
	even_ = kEven + much * by * (at > 0 ? kEvenTight : kEvenSoft) + kEvenWide * expander;
	odd_ = kOdd + much * by * (at > 0 ? kOddTight : kOddSoft);
	limit_ = 1 / std::sqrt(3 * odd_);                               // 원본은 이보다 큰 소리에서 3차가 접힘 → 거기서 멈춤
	const double cut = split_ ? 0 : 0.905 * by, a = cut / (1 - cut), b = a * (0.0108 + 0.0286 * std::pow(by, 6));
	const double at5 = (std::min)(5000.0, 0.3 * fs), k = 48000 * std::tan(kPi * at5 / 48000) / (fs * std::tan(kPi * at5 / fs));      // 원본은 48 kHz 에서 만든 필터. 전화 음질(8 kHz)에는 5 kHz 가 없음
	c.round.c = Bilinear(k * k, k * kRoundWidth * kRound, kRound * kRound, (1 + b) * k * k, (1 + a) * k * kRoundWidth * kRound, kRound * kRound, fs);
	c.dc.c = Bilinear(0, 1, 0, 0, 1, 5.2, fs);
	over_ = fs < 80000 ? 2 : 1;
	c.up.Init(10, 0.03), c.down.Init(10, 0.03);
	ch_.assign(static_cast<size_t>(channels), c);
	volt_ = slow_ = 0;
	ear_.z1 = ear_.z2 = 0;
}

void VitalProcessor::Reset()
{
	for (Channel& c : ch_)
	{
		for (Memory* m : {&c.soft, &c.open, &c.shut, &c.in, &c.load, &c.out, &c.tail})
			m->Reset();
		for (Filter* f : {&c.rumble, &c.round, &c.dc})
			f->z1 = f->z2 = 0;
		c.up.Reset(), c.down.Reset();
	}
	heardMem_.Reset();
	ear_.z1 = ear_.z2 = 0;
	volt_ = slow_ = 0;
}

void VitalProcessor::Process(double* const* x, int frames, bool linear)
{
	const bool comp = comp_ && !linear, warm = warm_ && !linear;
	double t[kChunk * 2], u[kChunk * 2];
	for (int at = 0; at < frames; at += kChunk)
	{
		const int n = (std::min)(static_cast<int>(kChunk), frames - at);
		for (size_t k = 0; k < ch_.size() && (on_ || split_); k++)
		{
			Channel& c = ch_[k];
			double* d = x[k] + at;
			for (int i = 0; i < n; i++)
				d[i] = c.rumble.Run(d[i]);
			c.rumble.Clean();
			if (split_)
			{
				c.soft.Run(soft_, d, t, n);
				std::copy(t, t + n, d);
			}
		}
		if (comp)
		{
			// 저항 하나를 채널이 같이 씀 (좌우가 흔들리지 않게): 다 더한 저음을 듣고 같이 움직임
			std::fill(t, t + n, 0.0);
			for (size_t k = 0; k < ch_.size(); k++)
			{
				ch_[k].in.Run(in_, x[k] + at, ch_[k].into.data(), n);
				for (int i = 0; i < n; i++)
					t[i] += x[k][at + i];
			}
			heardMem_.Run(heard_, t, u, n);
			for (int i = 0; i < n; i++)
			{
				const size_t s = static_cast<size_t>(i);
				const double v = Clamp(volt_ - kHalfStep, 0, kMost), flow = (1 - v) / (v + (1 - v) * loadNow_);      // 1 / (저항 + 임피던스)
				double seen = u[i];
				for (Channel& c : ch_)
				{
					const double amp = (c.into[s] - c.load.Peek()) * flow;
					c.back[s] = c.out.Peek() + outNow_ * amp;
					c.load.Push(load_, amp), c.out.Push(out_, amp);
					seen += c.back[s];
				}
				const double push = comp1_ * (std::max)(0.0, std::fabs(ear_.Run(seen)) * hear_ - kThreshold);
				const double rise = push > volt_ ? step_ * kRise : 0;
				volt_ = (volt_ + step_ * kShare * slow_ + rise * push) / (1 + step_ * (leak_ + kShare) + rise);
				slow_ = (slow_ + step_ * kShareBack * volt_) / (1 + step_ * kShareBack);
			}
			ear_.Clean();
			if (volt_ < 1e-9)
				volt_ = slow_ = 0;
		}
		for (size_t k = 0; k < ch_.size() && on_; k++)
		{
			Channel& c = ch_[k];
			double* d = x[k] + at;
			(comp ? c.shut : c.open).Run(comp ? shut_ : open_, d, t, n);
			std::copy(t, t + n, d);
			if (comp)
			{
				c.tail.Run(tail_, c.back.data(), t, n);
				for (int i = 0; i < n; i++)
					d[i] += t[i];
				c.load.Clean(), c.out.Clean();
			}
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
		if (warm)
			for (size_t k = 0; k < ch_.size(); k++)
			{
				Channel& c = ch_[k];
				double* d = x[k] + at;
				const double* h = t;
				if (over_ == 2)
					c.up.Up(d, t, n);
				else
					std::copy(d, d + n, t);
				for (int i = 0; i < n * over_; i++)
				{
					const double v = Clamp(t[i], -limit_, limit_);
					t[i] = v * v * (even_ - odd_ * v);
				}
				if (over_ == 2)
					c.down.Down(t, u, n), h = u;
				for (int i = 0; i < n; i++)
					d[i] += c.dc.Run(c.round.Run(h[i]));
				c.round.Clean(), c.dc.Clean();
			}
		if (gain_ != 1)
			for (size_t k = 0; k < ch_.size(); k++)
				for (int i = 0; i < n; i++)
					x[k][at + i] *= gain_;
	}
}
}  // namespace ddk
