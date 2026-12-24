// Vital DSP: 만료된 특허(US 7,352,872 · EP 1407544)의 구조 — 원음에 '거른 신호'를 나란히 더하고 빼는 음색 처리기.
//   VitalDSP: Process 50 Bass -30 BassComp 0 MidHi 3500 LCFreq 8000 LCGain 15 Expander 0 Harmonics 0 CompDrive 0 Gain -2.1
// 값: Process·BassComp·LCGain·Expander·Harmonics 0~100 %, Bass -100(Soft) ~ +100(Tight), MidHi·LCFreq Hz, Gain dB (음량 맞춤).
// 앱의 'Drive' 노브 = Harmonics(배음 세기) + CompDrive(저음 컴프레서가 소리를 이만큼(dB) 크게 봄).
//
//   MidHiOn 0 = Mid-Hi Tune 끔 (중고역 올림 · 중역 깎기 · 그 배음까지) → Process 는 저음 세기로만. 빠지면 1
//   BassOn 0 = 저음은 원음 그대로 (Bass 0 은 57 Hz 가 파인 소리라 따로 있음). 빠지면 1
//
//   out = x − P·LP2(14 kHz, Q = MidHi)·[x + 1.16·BP(57 Hz) + Bass·LP1(131 Hz)·(1 + 10.4·BP)] + LC·HP2(LCFreq)
// 상수는 공개된 실물 녹음(처리 전 · 후)과 실측 곡선에 맞춰 우리가 구한 값 (실물 회로 값이 아님).
// 같은 식이 app/core/vital.py 에도 있음 (자동 프리앰프 · 음량 맞춤) — 바꿀 때 같이.
// 배음(진공관 = 비대칭 tanh, LC 코일 = 대칭 tanh)은 4배(96 kHz 이상 2배, 192 kHz 1배) 샘플레이트에서 만들고 '더해진 부분'만 섞음 → 0 이면 완전히 깨끗함.
#pragma once

#include "Biquad.h"

#include <array>
#include <utility>
#include <vector>

namespace ddk
{
struct VitalParams
{
	double process = 0, bass = 0, bassComp = 0, midHi = 3500, lcFreq = 8000, lcGain = 0, expander = 0, harmonics = 0;
	double compDrive = 0;
	double midHiOn = 1, bassOn = 1;
	double gainDb = 0;
};

// 2배 올림 · 내림 (타원 반대역 IIR, 폴리페이즈 올패스 → 지연이 몇 샘플뿐)
class HalfBand
{
public:
	void Init(int coefs, double transition);
	void Up(const double* in, double* out, int n);     // n → 2n
	void Down(const double* in, double* out, int n);   // 2n → n
	void Reset();

private:
	double Path(int first, double x);
	std::vector<double> a_, x_, y_;
};

class VitalProcessor
{
public:
	// pairs: 좌우 짝 (Process 에 넘기는 채널 차례의 번호) — Stereo Expander 용
	void Init(const VitalParams& p, double fs, int channels, const std::vector<std::pair<int, int>>& pairs);
	// linear: 그래프를 잴 때 — 저음 컴프레서 · 배음을 끄고 선형 부분만
	void Process(double* const* x, int frames, bool linear);
	void Reset();

private:
	struct Filter   // TDF-II 한 단
	{
		BiquadCoeffs c;
		double z1 = 0, z2 = 0;
		double Run(double in)
		{
			const double y = c.b0 * in + z1;
			z1 = c.b1 * in - c.a1 * y + z2;
			z2 = c.b2 * in - c.a2 * y;
			return y;
		}
		void Clean();
	};
	struct Channel
	{
		Filter top, high, band, shelf, lc, dc1, dc2;
		HalfBand up1a, up1b, up2a, up2b, up3a, up3b, down1, down2;
	};
	static const int kChunk = 64;

	VitalParams p_;
	std::vector<Channel> ch_;
	std::vector<std::pair<int, int>> pairs_;
	double side_ = 0, tone_ = 1, dip_ = 0, lc_ = 0, gain_ = 1;
	double bassFixed_ = 0, bassBoost_ = 0;   // Bass 노브가 더하는 것: 그대로인 부분 / 컴프레서가 누르는 부분 (원래 저음보다 커진 만큼)
	double bassRef_ = 1;
	double k1_ = 0, k2_ = 0, k3_ = 0, mix2_ = 0;
	double env_ = 0, attack_ = 0, release_ = 0;
	double wide_ = 0;
	int over_ = 1;
	std::vector<std::array<double, kChunk>> boost_, hiSig_, lcSig_, sideSig_;
};
}  // namespace ddk
