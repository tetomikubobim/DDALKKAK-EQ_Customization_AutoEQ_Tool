#include "Fft.h"

#include <cmath>

namespace ddk
{
static const double kPi = 3.14159265358979323846;

int NextPow2(int n)
{
	int p = 1;
	while (p < n)
		p <<= 1;
	return p;
}

void RealFft::Init(int n)
{
	n_ = n;
	h_ = n / 2;
	if (n < 4)
		return;
	int bits = 0;
	while ((1 << bits) < h_)
		bits++;
	stages_ = bits;
	rev_.assign(h_, 0);
	for (int i = 0; i < h_; i++)
	{
		int r = 0;
		for (int b = 0; b < bits; b++)
			if (i & (1 << b))
				r |= 1 << (bits - 1 - b);
		rev_[i] = r;
	}
	tw_.resize(h_ / 2 > 0 ? h_ / 2 : 1);
	for (int i = 0; i < h_ / 2; i++)
		tw_[i] = std::polar(1.0, -2.0 * kPi * i / h_);
	rtw_.resize(h_);
	for (int k = 0; k < h_; k++)
		rtw_[k] = std::polar(1.0, -2.0 * kPi * k / n_);
	work_.resize(h_);
}

void RealFft::BitReverse()
{
	for (int i = 0; i < h_; i++)
		if (i < rev_[i])
			std::swap(work_[i], work_[rev_[i]]);
}

void RealFft::Butterflies(int len, bool inverse)
{
	std::complex<double>* a = work_.data();
	int half = len >> 1, step = h_ / len;
	for (int i = 0; i < h_; i += len)
		for (int j = 0; j < half; j++)
		{
			const double wr = tw_[j * step].real(), wi = inverse ? -tw_[j * step].imag() : tw_[j * step].imag();
			double* p = reinterpret_cast<double*>(&a[i + j]);
			double* q = reinterpret_cast<double*>(&a[i + j + half]);
			const double vr = q[0] * wr - q[1] * wi, vi = q[0] * wi + q[1] * wr;
			q[0] = p[0] - vr, q[1] = p[1] - vi;
			p[0] += vr, p[1] += vi;
		}
}

void RealFft::ForwardStep(int s, const double* x, std::complex<double>* X)
{
	if (s == 0)
	{
		// 짝·홀 샘플을 복소수 하나로 묶어 n/2 FFT 한 번
		for (int i = 0; i < h_; i++)
			work_[i] = {x[2 * i], x[2 * i + 1]};
		BitReverse();
	}
	else if (s <= stages_)
		Butterflies(2 << (s - 1), false);
	else
	{
		X[0] = {work_[0].real() + work_[0].imag(), 0.0};
		X[h_] = {work_[0].real() - work_[0].imag(), 0.0};
		for (int k = 1; k < h_; k++)
		{
			std::complex<double> a = work_[k], b = std::conj(work_[h_ - k]);
			std::complex<double> e = (a + b) * 0.5;                                // 짝
			std::complex<double> o = (a - b) * std::complex<double>(0.0, -0.5);   // 홀
			X[k] = e + rtw_[k] * o;
		}
	}
}

void RealFft::InverseStep(int s, const std::complex<double>* X, double* x)
{
	if (s == 0)
	{
		for (int k = 0; k < h_; k++)
		{
			std::complex<double> a = X[k], b = std::conj(X[h_ - k]);
			std::complex<double> e = (a + b) * 0.5;
			std::complex<double> o = (a - b) * 0.5 * std::conj(rtw_[k]);
			work_[k] = e + std::complex<double>(0.0, 1.0) * o;
		}
		BitReverse();
	}
	else if (s <= stages_)
		Butterflies(2 << (s - 1), true);
	else
	{
		double sc = 1.0 / h_;
		for (int i = 0; i < h_; i++)
		{
			x[2 * i] = work_[i].real() * sc;
			x[2 * i + 1] = work_[i].imag() * sc;
		}
	}
}

void RealFft::Forward(const double* x, std::complex<double>* X)
{
	for (int s = 0; s < Steps(); s++)
		ForwardStep(s, x, X);
}

void RealFft::Inverse(const std::complex<double>* X, double* x)
{
	for (int s = 0; s < Steps(); s++)
		InverseStep(s, X, x);
}
}  // namespace ddk
