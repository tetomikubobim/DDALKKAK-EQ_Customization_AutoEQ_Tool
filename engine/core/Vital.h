// 딸깍 인핸서 (VitalDSP): 만료된 특허(US 7,352,872 · EP 1407544)의 구조 — 원음에 '거른 신호'를 나란히 더하고 빼는 음색 처리기.
//   VitalDSP: Process 40 Bass -12 BassComp 0 MidHi 3500 LCFreq 8000 LCGain 15 Expander 0 Drive 0 Harmonics 1 Gain -2.1
// 값: Process·BassComp·LCGain·Expander·Soft 0~100 %, Bass -100(Soft) ~ +100(Tight), MidHi·LCFreq Hz, Drive dB (필터로 들어가는 크기), Gain dB (음량 맞춤).
//   Split 1 = 저음을 두 단으로: 같은 회로가 앞에 하나 더 (세기 고정, 저음은 Soft 만) → Bass 는 뒤 단의 Tight. Drive 는 앞 단에만, 나머지는 뒤 단에만 걸림
//   Harmonics 1 = 원본의 배음 (아주 작음. 큰 저음에서 Process 만큼 진해짐)
//
//   MidHiOn 0 = Mid-Hi Tune 끔 (중고역 올림 · 중역 덜기) → Process 는 저음 세기로만. 빠지면 1
//   BassOn 0 = 저음은 원음 그대로 (Bass 0 은 50~60 Hz 가 파인 소리라 따로 있음). 빠지면 1
//
//   out = (1 + 중역 덜기)·(1 + Drive·LC)·x + Drive·세기(Process)·(P·x − T·V·x),   x = 3 Hz 고역통과를 지난 소리
//   P · T = Mid-Hi Tune 만큼 달라지는 고음 쪽 필터, V = Bass 노브만큼 달라지는 저음 필터. Bass Comp 는 V 안에 물린 저항이 소리 크기만큼 커지는 것
// 상수와 표(VitalTables.h)는 원본(Mk3-T)에 시험 신호를 통과시켜 잰 응답에 우리가 맞춘 값 (회로도 값이 아님). 공개된 실물 녹음과도 대조함.
// 같은 식이 app/core/vital.py 에도 있음 (그래프 · 자동 프리앰프 · 음량 맞춤) — 바꿀 때 같이.
// 디지털 필터는 Init 때 그 식의 응답에 맞춰 새로 만듦 (극은 식에서, 나머지는 최소제곱) → 샘플레이트가 달라도 20 kHz 까지 같은 소리.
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
	double drive = 0, split = 0, soft = 0;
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
	double WarmMs() const { return comp_ ? 60 : 0; }   // 새로 만들어지면 저음 컴프레서가 눌릴 때까지 이만큼 (안 그러면 노브를 돌릴 때마다 저음이 툭 커짐)

	// 나란히 더하는 필터: 앞의 탭 셋 + 2차 단들
	struct Bank
	{
		std::array<double, 3> tap{};
		std::vector<BiquadCoeffs> sec;
	};

private:
	static const int kChunk = 64;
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
	struct Memory   // Bank 하나가 기억하는 것
	{
		std::vector<double> z;                   // 단마다 둘 (TDF-II)
		double x1 = 0, x2 = 0;
		void Fit(const Bank& b);
		void Run(const Bank& b, const double* in, double* out, int n);
		double Peek() const;                     // 다음 입력이 0 이면 나올 값 (탭은 하나만 쓰는 Bank 에서)
		void Push(const Bank& b, double in);
		void Clean();
		void Reset();
	};
	struct Channel
	{
		Filter rumble, round, dc;
		Memory soft, open, shut, in, load, out, tail;
		HalfBand up, down;
		std::array<double, kChunk> into, back;   // 저항 앞의 신호, 저항을 지나온 저음
	};

	bool split_ = false, on_ = false, comp_ = false, warm_ = false;
	Bank soft_, open_, shut_, tail_;             // 앞 단 / 뒤 단 (저음 저항이 열렸을 때 · 닫혔을 때) / 저항을 지나온 저음이 나가는 길
	Bank in_, load_, out_, heard_;               // 저항 앞, 저항이 보는 임피던스, 저항 뒤, 컴프레서가 듣는 닫힌 저음
	double loadNow_ = 0, outNow_ = 0;            // 그 둘을 바로 지나가는 몫
	double hear_ = 0, comp1_ = 0, leak_ = 0, step_ = 0;   // 듣는 배수, 노브 값, 샘 (1/초), 한 샘플 (초)
	double volt_ = 0, slow_ = 0;                 // 제어 전압: 축전기 둘
	double even_ = 0, odd_ = 0, limit_ = 0;      // 배음: 2차 · 3차 계수, 3차가 접히기 직전의 크기
	double wide_ = 0, gain_ = 1;
	int over_ = 1;
	std::vector<Channel> ch_;
	std::vector<std::pair<int, int>> pairs_;
	Memory heardMem_;
	Filter ear_;
};
}  // namespace ddk
