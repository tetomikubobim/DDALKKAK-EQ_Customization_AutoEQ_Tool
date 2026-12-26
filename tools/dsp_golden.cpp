// 폰 앱 시험용: 정해진 소리를 엔진의 딸깍 인핸서 · 디에서 · 진공관에 통과시킨 값을 그대로 적음 (tools/make_dsp_golden.py 가 빌드해서 부름).
// 입력 한 줄 = 'V' + 값 14개 (VitalParams 차례) 또는 'D' + 세기 · 주파수 · 들어오는 크기, 'T' + 따뜻함 · 또렷함 · 들어오는 크기, 출력 한 줄 = 고른 샘플 (좌우 번갈아)
#include "../engine/core/DeEsser.h"
#include "../engine/core/Tube.h"
#include "../engine/core/Vital.h"
#include <cmath>
#include <cstdio>

static void Print(const std::vector<double>& l, const std::vector<double>& r, int from, int step)
{
	for (size_t i = static_cast<size_t>(from); i < l.size(); i += static_cast<size_t>(step))
		printf("%.9g %.9g ", l[i], r[i]);
	printf("\n");
}

// 1 kHz 목소리 위에 7 kHz 가 0.05초씩 튀었다 사라짐 (오른쪽은 더 작게)
static void DeEss(double amount, double freq, double level)
{
	const int n = 14400;
	const double w = 2 * 3.14159265358979323846 / 48000;
	std::vector<double> l(n), r(n);
	for (int i = 0; i < n; i++)
	{
		const double s = i / 2400 % 2 ? 0.3 * std::sin(w * 7000 * i) : 0;
		l[i] = level * (0.2 * std::sin(w * 1000 * i) + s);
		r[i] = level * (0.1 * std::sin(w * 700 * i) + 0.5 * s);
	}
	ddk::DeEsser d;
	d.Init({amount, freq}, 48000, 2);
	for (int at = 0; at < n; at += 480)
	{
		double* x[2] = {&l[at], &r[at]};
		d.Process(x, 480);
	}
	Print(l, r, 0, 23);
}

// 저음 · 중역 · 고음이 섞인 소리 (오른쪽은 다르게)
static void Tubes(double warm, double clear, double level)
{
	const int n = 9600;
	const double w = 2 * 3.14159265358979323846 / 48000;
	std::vector<double> l(n), r(n);
	for (int i = 0; i < n; i++)
	{
		l[i] = level * (0.3 * std::sin(w * 90 * i) + 0.2 * std::sin(w * 1234 * i) + 0.1 * std::sin(w * 7000 * i));
		r[i] = level * (0.2 * std::sin(w * 130 * i) + 0.15 * std::sin(w * 2500 * i) + 0.1 * std::sin(w * 15000 * i));
	}
	ddk::Tube t;
	t.Init({warm, clear}, 48000, 2);
	for (int at = 0; at < n; at += 480)
	{
		double* x[2] = {&l[at], &r[at]};
		t.Process(x, 480);
	}
	Print(l, r, 0, 11);
}

int main()
{
	const int n = 9600, from = 7680, step = 7;
	const double w = 2 * 3.14159265358979323846 / 48000;
	ddk::VitalParams p;
	char kind;
	while (scanf(" %c", &kind) == 1)
	{
		if (kind == 'D')
		{
			double a, f, g;
			if (scanf("%lf %lf %lf", &a, &f, &g) != 3)
				return 1;
			DeEss(a, f, g);
			continue;
		}
		if (kind == 'T')
		{
			double a, f, g;
			if (scanf("%lf %lf %lf", &a, &f, &g) != 3)
				return 1;
			Tubes(a, f, g);
			continue;
		}
		if (scanf("%lf %lf %lf %lf %lf %lf %lf %lf %lf %lf %lf %lf %lf %lf", &p.process, &p.bass, &p.bassComp, &p.midHi, &p.lcFreq, &p.lcGain,
		&p.expander, &p.harmonics, &p.drive, &p.midHiOn, &p.bassOn, &p.split, &p.soft, &p.gainDb) != 14)
			return 1;
		ddk::VitalProcessor v;
		v.Init(p, 48000, 2, {{0, 1}});
		std::vector<double> l(n), r(n);
		for (int i = 0; i < n; i++)
		{
			l[i] = 0.4 * std::sin(w * 50 * i) + 0.2 * std::sin(w * 1234 * i) + 0.1 * std::sin(w * 7000 * i);
			r[i] = 0.3 * std::sin(w * 63 * i) + 0.15 * std::sin(w * 2500 * i) + 0.1 * std::sin(w * 11000 * i);
		}
		for (int at = 0; at < n; at += 480)
		{
			double* x[2] = {&l[at], &r[at]};
			v.Process(x, 480, false);
		}
		Print(l, r, from, step);
	}
	return 0;
}
