#include "Loudness.h"

#include <algorithm>
#include <cmath>

namespace ddk
{
const double kIsoFreqs[29] = {20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250,
	1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500};
static const double kAf[29] = {0.532, 0.506, 0.480, 0.455, 0.432, 0.409, 0.387, 0.367, 0.349, 0.330, 0.315, 0.301, 0.288,
	0.276, 0.267, 0.259, 0.253, 0.250, 0.246, 0.244, 0.243, 0.243, 0.243, 0.242, 0.242, 0.245, 0.254, 0.271, 0.301};
static const double kLu[29] = {-31.6, -27.2, -23.0, -19.1, -15.9, -13.0, -10.3, -8.1, -6.2, -4.5, -3.1, -2.0, -1.1, -0.4,
	0.0, 0.3, 0.5, 0.0, -2.7, -4.1, -1.0, 1.7, 2.5, 1.2, -2.1, -7.1, -11.2, -10.7, -3.1};
static const double kTf[29] = {78.5, 68.7, 59.5, 51.1, 44.0, 37.5, 31.5, 26.5, 22.1, 17.9, 14.4, 11.4, 8.6, 6.2, 4.4, 3.0,
	2.2, 2.4, 3.5, 1.7, -1.3, -4.2, -6.0, -5.4, -1.5, 6.0, 12.6, 13.9, 12.3};

double EqualLoudnessSpl(int i, double phon)
{
	const double af = kAf[i];
	const double a = 4.47e-3 * (std::pow(10.0, 0.025 * phon) - 1.15) +
		std::pow(0.4 * std::pow(10.0, (kTf[i] + kLu[i]) / 10.0 - 9.0), af);
	return 10.0 / af * std::log10((std::max)(a, 1e-12)) - kLu[i] + 94.0;
}

// 등청감 차이를 0.5 dB 안으로 따라가는 고정 필터 넷 (게인만 바뀜)
struct Shape
{
	FilterType type;
	double fc, q;
};
static const Shape kShapes[LoudnessTable::kFilters] = {{FilterType::LowShelf, 60, 0.4}, {FilterType::LowShelf, 420, 0.6},
	{FilterType::Peaking, 3000, 0.5}, {FilterType::HighShelf, 11000, 0.8}};

BiquadCoeffs LoudnessTable::Design(int k, double gainDb) const
{
	BiquadSpec s;
	s.type = kShapes[k].type;
	s.fc = kShapes[k].fc;
	s.width = kShapes[k].q;
	s.gainDb = gainDb;
	return DesignBiquad(s, fs_);
}

static bool Solve4(double a[4][5])
{
	for (int c = 0; c < 4; c++)
	{
		int p = c;
		for (int r = c + 1; r < 4; r++)
			if (std::fabs(a[r][c]) > std::fabs(a[p][c]))
				p = r;
		if (std::fabs(a[p][c]) < 1e-12)
			return false;
		for (int j = 0; j < 5; j++)
			std::swap(a[c][j], a[p][j]);
		for (int r = 0; r < 4; r++)
			if (r != c)
			{
				const double m = a[r][c] / a[c][c];
				for (int j = c; j < 5; j++)
					a[r][j] -= m * a[c][j];
			}
	}
	return true;
}

void LoudnessTable::Build(double refPhon, double refDb, double amount, double fs)
{
	vol_.clear();
	pts_.clear();
	refDb_ = refDb;
	fs_ = fs;
	refPhon = (std::min)(90.0, (std::max)(40.0, refPhon));
	amount = (std::min)(1.0, (std::max)(0.0, amount));
	int n = 0;
	while (n < 29 && kIsoFreqs[n] < fs * 0.45)
		n++;
	auto add = [&](double phon) {
		double want[29];
		for (int i = 0; i < n; i++)
			want[i] = amount * ((EqualLoudnessSpl(i, phon) - phon) - (EqualLoudnessSpl(i, refPhon) - refPhon));
		Point p;
		double resp[4][29];
		p.gain = {1, 1, 1, 1};
		for (int it = 0; it < 6; it++)   // 셸프 모양이 게인에 따라 조금 달라서 몇 번 되풀이
		{
			double m[4][5] = {};
			for (int k = 0; k < 4; k++)
			{
				const double g = std::fabs(p.gain[k]) > 0.05 ? p.gain[k] : 0.5;
				const BiquadCoeffs c = Design(k, g);
				for (int i = 0; i < n; i++)
					resp[k][i] = c.passThrough ? 0.0 : BiquadResponseDb(c, kIsoFreqs[i], fs) / g;
			}
			for (int a = 0; a < 4; a++)
			{
				for (int b = 0; b < 4; b++)
					for (int i = 0; i < n; i++)
						m[a][b] += resp[a][i] * resp[b][i];
				m[a][a] += 1e-9;
				for (int i = 0; i < n; i++)
					m[a][4] += resp[a][i] * want[i];
			}
			if (!Solve4(m))
				break;
			for (int k = 0; k < 4; k++)
				p.gain[k] = m[k][4] / m[k][k];
		}
		double peak = 0;
		for (int i = 0; i < n; i++)
		{
			double v = 0;
			for (int k = 0; k < 4; k++)
			{
				const BiquadCoeffs c = Design(k, p.gain[k]);
				v += c.passThrough ? 0.0 : BiquadResponseDb(c, kIsoFreqs[i], fs);
			}
			peak = (std::max)(peak, v);
		}
		p.preamp = -peak;
		// 내린 만큼 실제로 더 작게 들림 → 이 보정이 맞는 볼륨 = (phon 차이) + 내린 양
		const double v = refDb + (phon - refPhon) + peak;
		if (vol_.empty() || v > vol_.back() + 1e-6)
		{
			vol_.push_back(v);
			pts_.push_back(p);
		}
	};
	for (double phon = 20; phon <= 100.0; phon += 1.0)
	{
		add(phon);
		if (phon < refPhon && phon + 1.0 > refPhon)
			add(refPhon);
	}
}

LoudnessTable::Point LoudnessTable::At(double v) const
{
	if (pts_.empty())
		return {};
	if (v <= vol_.front())
		return pts_.front();
	if (v >= vol_.back())
		return pts_.back();
	const size_t i = static_cast<size_t>(std::upper_bound(vol_.begin(), vol_.end(), v) - vol_.begin());
	const double t = (v - vol_[i - 1]) / (vol_[i] - vol_[i - 1]);
	Point p;
	for (int k = 0; k < kFilters; k++)
		p.gain[k] = pts_[i - 1].gain[k] * (1 - t) + pts_[i].gain[k] * t;
	p.preamp = pts_[i - 1].preamp * (1 - t) + pts_[i].preamp * t;
	return p;
}
}  // namespace ddk
