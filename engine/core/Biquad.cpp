#include "Biquad.h"

#include "Text.h"

#include <cmath>
#include <complex>

namespace ddk
{
static const double kPi = 3.14159265358979323846;

BiquadCoeffs DesignBiquad(const BiquadSpec& spec, double fs)
{
	BiquadCoeffs c;
	const bool shelf = spec.type == FilterType::LowShelf || spec.type == FilterType::HighShelf;
	const bool gainType = shelf || spec.type == FilterType::Peaking;
	const double A = gainType ? std::pow(10.0, spec.gainDb / 40.0) : std::pow(10.0, spec.gainDb / 20.0);

	double f = spec.fc;
	if (shelf && spec.cornerFreq)
	{
		double s = spec.width;
		if (spec.widthKind == WidthKind::Q)
		{
			double q = spec.width;
			s = 1.0 / ((1.0 / (q * q) - 2.0) / (A + 1.0 / A) + 1.0);
		}
		double factor = std::pow(10.0, std::fabs(spec.gainDb) / 80.0 / s);
		f = spec.type == FilterType::LowShelf ? f * factor : f / factor;
	}

	const double w0 = 2 * kPi * f / fs;
	const double cw = std::cos(w0), sw = std::sin(w0);

	if (spec.type == FilterType::AllPass && spec.order == 1)
	{
		double t = std::tan(kPi * f / fs);
		double k = (t - 1) / (t + 1);
		c.b0 = k;
		c.b1 = 1;
		c.b2 = 0;
		c.a1 = k;
		c.a2 = 0;
	}
	else
	{
		double alpha;
		if (spec.widthKind == WidthKind::Q)
			alpha = sw / (2 * spec.width);
		else if (spec.widthKind == WidthKind::Slope)
			alpha = sw / 2 * std::sqrt((A + 1 / A) * (1 / spec.width - 1) + 2);
		else
			alpha = sw * std::sinh(std::log(2.0) / 2 * spec.width * w0 / sw);
		const double beta = 2 * std::sqrt(A) * alpha;

		double b0, b1, b2, a0, a1, a2;
		switch (spec.type)
		{
		case FilterType::LowPass:
			b0 = (1 - cw) / 2, b1 = 1 - cw, b2 = (1 - cw) / 2;
			a0 = 1 + alpha, a1 = -2 * cw, a2 = 1 - alpha;
			break;
		case FilterType::HighPass:
			b0 = (1 + cw) / 2, b1 = -(1 + cw), b2 = (1 + cw) / 2;
			a0 = 1 + alpha, a1 = -2 * cw, a2 = 1 - alpha;
			break;
		case FilterType::BandPass:
			b0 = alpha, b1 = 0, b2 = -alpha;
			a0 = 1 + alpha, a1 = -2 * cw, a2 = 1 - alpha;
			break;
		case FilterType::Notch:
			b0 = 1, b1 = -2 * cw, b2 = 1;
			a0 = 1 + alpha, a1 = -2 * cw, a2 = 1 - alpha;
			break;
		case FilterType::AllPass:
			b0 = 1 - alpha, b1 = -2 * cw, b2 = 1 + alpha;
			a0 = 1 + alpha, a1 = -2 * cw, a2 = 1 - alpha;
			break;
		case FilterType::Peaking:
			b0 = 1 + alpha * A, b1 = -2 * cw, b2 = 1 - alpha * A;
			a0 = 1 + alpha / A, a1 = -2 * cw, a2 = 1 - alpha / A;
			break;
		case FilterType::LowShelf:
			b0 = A * ((A + 1) - (A - 1) * cw + beta);
			b1 = 2 * A * ((A - 1) - (A + 1) * cw);
			b2 = A * ((A + 1) - (A - 1) * cw - beta);
			a0 = (A + 1) + (A - 1) * cw + beta;
			a1 = -2 * ((A - 1) + (A + 1) * cw);
			a2 = (A + 1) + (A - 1) * cw - beta;
			break;
		case FilterType::HighShelf:
		default:
			b0 = A * ((A + 1) + (A - 1) * cw + beta);
			b1 = -2 * A * ((A - 1) + (A + 1) * cw);
			b2 = A * ((A + 1) + (A - 1) * cw - beta);
			a0 = (A + 1) - (A - 1) * cw + beta;
			a1 = 2 * ((A - 1) - (A + 1) * cw);
			a2 = (A + 1) - (A - 1) * cw - beta;
			break;
		}
		c.b0 = b0 / a0, c.b1 = b1 / a0, c.b2 = b2 / a0, c.a1 = a1 / a0, c.a2 = a2 / a0;
	}

	bool finite = std::isfinite(c.b0) && std::isfinite(c.b1) && std::isfinite(c.b2) && std::isfinite(c.a1) &&
		std::isfinite(c.a2);
	bool stable = finite && std::fabs(c.a2) < 1.0 && std::fabs(c.a1) < 1.0 + c.a2;
	if (!stable)
	{
		c = BiquadCoeffs();
		c.passThrough = true;
	}
	return c;
}

double BiquadResponseDb(const BiquadCoeffs& c, double f, double fs)
{
	std::complex<double> z1 = std::polar(1.0, -2 * kPi * f / fs);
	std::complex<double> z2 = z1 * z1;
	std::complex<double> h = (c.b0 + c.b1 * z1 + c.b2 * z2) / (1.0 + c.a1 * z1 + c.a2 * z2);
	return 20 * std::log10(std::abs(h) + 1e-300);
}

// ---------- 필터 줄 해석 ----------
namespace
{
// params 에서 key 다음 숫자를 찾음 ("Fc", "Gain", "Q" …). 대소문자 구분, 단어 경계.
bool FindValue(const std::wstring& s, const std::wstring& key, double& out, size_t* endPos = nullptr)
{
	size_t pos = 0;
	while ((pos = s.find(key, pos)) != std::wstring::npos)
	{
		bool startOk = pos == 0 || iswspace(s[pos - 1]);
		size_t p = pos + key.size();
		if (startOk && (p >= s.size() || iswspace(s[p]) || iswdigit(s[p]) || s[p] == L'-' || s[p] == L'+' ||
						   s[p] == L'.'))
		{
			if (ReadNumber(s, p, out))
			{
				if (endPos)
					*endPos = p;
				return true;
			}
		}
		pos += key.size();
	}
	return false;
}
}  // namespace

bool ParseFilterLine(const std::wstring& paramsIn, BiquadSpec& out, bool& off, bool& isIir, std::vector<double>& iirB,
	std::vector<double>& iirA, std::wstring& error)
{
	off = false;
	isIir = false;
	std::wstring params = Trim(paramsIn);
	std::vector<std::wstring> words = SplitWs(params);
	if (words.empty())
	{
		error = L"empty filter line";
		return false;
	}
	if (words[0] == L"OFF")
	{
		off = true;
		return true;
	}
	if (words[0] != L"ON")
	{
		error = L"expected ON or OFF";
		return false;
	}
	if (words.size() < 2)
	{
		error = L"no filter type";
		return false;
	}
	// 종류: 글자만 (LS 6dB 의 6dB 는 기울기)
	std::wstring typeWord;
	for (wchar_t c : words[1])
	{
		if (!iswalpha(c))
			break;
		typeWord += c;
	}
	size_t typeEnd = params.find(words[1]) + typeWord.size();
	std::wstring rest = params.substr(typeEnd);

	if (typeWord == L"None")
	{
		off = true;
		return true;
	}
	if (typeWord == L"IIR")
	{
		isIir = true;
		double order;
		if (!FindValue(rest, L"Order", order) || order < 1 || order != std::floor(order) || order > 64)
		{
			error = L"IIR needs Order <n>";
			return false;
		}
		size_t c = rest.find(L"Coefficients");
		if (c == std::wstring::npos)
		{
			error = L"IIR needs Coefficients";
			return false;
		}
		std::vector<double> nums;
		size_t p = c + 12;
		double v;
		while (ReadNumber(rest, p, v))
			nums.push_back(v);
		size_t n = static_cast<size_t>(order) + 1;
		if (nums.size() != 2 * n)
		{
			error = L"IIR of order " + FormatNumber(order) + L" needs " + std::to_wstring(2 * n) + L" coefficients";
			return false;
		}
		iirB.assign(nums.begin(), nums.begin() + n);
		iirA.assign(nums.begin() + n, nums.end());
		if (iirA[0] == 0)
		{
			error = L"a0 must not be 0";
			return false;
		}
		return true;
	}

	struct T
	{
		const wchar_t* name;
		FilterType type;
	} types[] = {{L"PK", FilterType::Peaking}, {L"PEQ", FilterType::Peaking}, {L"Modal", FilterType::Peaking},
		{L"LP", FilterType::LowPass}, {L"LPQ", FilterType::LowPass}, {L"HP", FilterType::HighPass},
		{L"HPQ", FilterType::HighPass}, {L"BP", FilterType::BandPass}, {L"LS", FilterType::LowShelf},
		{L"LSC", FilterType::LowShelf}, {L"HS", FilterType::HighShelf}, {L"HSC", FilterType::HighShelf},
		{L"NO", FilterType::Notch}, {L"AP", FilterType::AllPass}};
	bool found = false;
	for (auto& t : types)
		if (typeWord == t.name)
		{
			out.type = t.type;
			found = true;
		}
	if (!found)
	{
		error = L"unrecognized filter type \"" + typeWord + L"\"";
		return false;
	}
	const FilterType ty = out.type;
	const bool shelf = ty == FilterType::LowShelf || ty == FilterType::HighShelf;

	// Fc
	double v;
	size_t fcEnd = 0;
	if (!FindValue(rest, L"Fc", v, &fcEnd))
	{
		error = L"no frequency given";
		return false;
	}
	out.fc = v;
	// Gain
	out.gainDb = 0;
	if (FindValue(rest, L"Gain", v))
	{
		if (ty == FilterType::Peaking || shelf || ty == FilterType::BandPass)
			out.gainDb = v;
	}
	else if (ty == FilterType::Peaking || shelf)
	{
		error = L"no gain given";
		return false;
	}
	// 폭
	double width = 0;
	WidthKind kind = WidthKind::Q;
	if (FindValue(rest, L"Q", v))
		width = v, kind = WidthKind::Q;
	{
		size_t b = rest.find(L"BW");
		if (b != std::wstring::npos && !shelf)
		{
			double bw;
			if (FindValue(rest.substr(b), L"Oct", bw))
				width = bw, kind = WidthKind::Bandwidth;
		}
	}
	// 셸프 기울기: 종류 바로 뒤 "<n> dB" 또는 "<n>dB"
	{
		size_t p = 0;
		double slope;
		if (ReadNumber(rest, p, slope))
		{
			size_t q = p;
			while (q < rest.size() && iswspace(rest[q]))
				q++;
			if (rest.compare(q, 2, L"dB") == 0 && shelf)
				width = slope, kind = WidthKind::Slope;
		}
	}
	// AP 차수
	out.order = 2;
	if (ty == FilterType::AllPass && FindValue(rest, L"Order", v))
	{
		if (v == 1)
			out.order = 1;
		else if (v != 2)
		{
			error = L"the order must be 1 or 2";
			return false;
		}
	}

	out.cornerFreq = false;
	if (width == 0)
	{
		if (ty == FilterType::Peaking || (ty == FilterType::AllPass && out.order == 2))
		{
			error = L"no Q or bandwidth given";
			return false;
		}
		if (ty == FilterType::LowPass || ty == FilterType::HighPass || ty == FilterType::BandPass)
			width = 0.70710678118654752, kind = WidthKind::Q;
		else if (shelf)
			width = 0.9, kind = WidthKind::Slope;
		else if (ty == FilterType::Notch)
			width = 30.0, kind = WidthKind::Q;
		else
			width = 0.7071, kind = WidthKind::Q;
	}
	else if (shelf)
	{
		if (kind == WidthKind::Slope)
			width /= 12.0;
		if (typeWord.back() != L'C')
			out.cornerFreq = true;
	}
	if (!(out.fc > 0) || !(width > 0))
	{
		error = L"frequency, Q, bandwidth and slope must be positive";
		return false;
	}
	out.width = width;
	out.widthKind = kind;
	return true;
}

// ---------- 처리 ----------
void BiquadChain::Set(const std::vector<BiquadCoeffs>& sections, int channels)
{
	sec_.clear();
	for (auto& s : sections)
		if (!s.passThrough)
			sec_.push_back(s);
	channels_ = channels;
	z_.assign(static_cast<size_t>(channels) * sec_.size() * 2, 0.0);
}

void BiquadChain::Reset()
{
	std::fill(z_.begin(), z_.end(), 0.0);
}

void BiquadChain::Process(int ch, double* x, int n)
{
	const size_t ns = sec_.size();
	if (ns == 0)
		return;
	double* z = &z_[static_cast<size_t>(ch) * ns * 2];
	for (size_t s = 0; s < ns; s++)
	{
		const BiquadCoeffs& c = sec_[s];
		double z1 = z[2 * s], z2 = z[2 * s + 1];
		for (int i = 0; i < n; i++)
		{
			double in = x[i];
			double y = c.b0 * in + z1;
			z1 = c.b1 * in - c.a1 * y + z2;
			z2 = c.b2 * in - c.a2 * y;
			x[i] = y;
		}
		// 아주 작은 값(디노멀) 정리
		if (std::fabs(z1) < 1e-300)
			z1 = 0;
		if (std::fabs(z2) < 1e-300)
			z2 = 0;
		z[2 * s] = z1, z[2 * s + 1] = z2;
	}
}

void IirFilter::Set(const std::vector<double>& b, const std::vector<double>& a, int channels)
{
	order_ = static_cast<int>(a.size()) - 1;
	b_.resize(a.size());
	a_.resize(a.size());
	for (size_t i = 0; i < a.size(); i++)
	{
		b_[i] = b[i] / a[0];
		a_[i] = a[i] / a[0];
	}
	channels_ = channels;
	z_.assign(static_cast<size_t>(channels) * (order_ + 1), 0.0);
}

void IirFilter::Process(int ch, double* x, int n)
{
	double* z = &z_[static_cast<size_t>(ch) * (order_ + 1)];
	for (int i = 0; i < n; i++)
	{
		double in = x[i];
		double y = b_[0] * in + z[0];
		for (int k = 1; k < order_; k++)
			z[k - 1] = b_[k] * in - a_[k] * y + z[k];
		z[order_ - 1] = b_[order_] * in - a_[order_] * y;
		x[i] = std::isfinite(y) ? y : 0.0;
	}
}
}  // namespace ddk
