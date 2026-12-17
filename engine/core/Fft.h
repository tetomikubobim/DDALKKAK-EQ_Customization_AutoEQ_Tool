// 실수 FFT (크기 2의 거듭제곱). 직접 구현 — 외부 라이브러리 없음.
#pragma once

#include <complex>
#include <vector>

namespace ddk
{
class RealFft
{
public:
	explicit RealFft(int n = 0) { Init(n); }
	void Init(int n);   // n: 2의 거듭제곱, 4 이상
	int Size() const { return n_; }

	// x[n] → X[n/2+1]
	void Forward(const double* x, std::complex<double>* X);
	// X[n/2+1] → x[n] (1/n 정규화 포함)
	void Inverse(const std::complex<double>* X, double* x);

	// 나눠서 하기: 같은 계산을 Steps() 번에 나눔 (0 부터 차례로, 사이에 다른 Forward/Inverse 를 부르지 말 것).
	// 오디오 스레드에서 큰 FFT 를 여러 호출에 고르게 나누려고 — 단계마다 일이 비슷함.
	int Steps() const { return stages_ + 2; }
	void ForwardStep(int s, const double* x, std::complex<double>* X);
	void InverseStep(int s, const std::complex<double>* X, double* x);

private:
	void Butterflies(int len, bool inverse);
	void BitReverse();

	int n_ = 0, h_ = 0;   // h_ = n/2 (복소 FFT 크기)
	int stages_ = 0;      // log2(h_)
	std::vector<int> rev_;
	std::vector<std::complex<double>> tw_;    // 복소 FFT 회전 인자 (h_/2)
	std::vector<std::complex<double>> rtw_;   // 실수 분리용 (h_)
	std::vector<std::complex<double>> work_;
};

int NextPow2(int n);
}  // namespace ddk
