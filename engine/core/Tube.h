// 딸깍 진공관: Tube: Warm 30 Clear 0
//   Warm  (따뜻함, 0 ~ 100): 진공관을 세게 미는 정도. 2차 배음이 많고 큰 소리가 눌림 (잰 곡선, TubeTables.h)
//   Clear (또렷함, 0 ~ 100): 코일 회로로 중고역을 올림 — 진공관 앞에서. 끝으로 갈수록 6 kHz 쪽이 솟음
// 차례: 코일 -> 고음 덜기(따뜻할수록 맨 위 고음이 조금 어두움) -> 곡선 -> 직류 빼기. 필터는 들어온 샘플레이트에서, 곡선만 샘플레이트를 높여서
// 세기를 바꿔도 소리 크기는 비슷하게 맞춤 (음악 크기 -14 dBFS 기준). kLatency 만큼 늦음 (128 kHz 이상은 안 늦음).
#pragma once

#include <array>
#include <vector>

namespace ddk
{
struct TubeParams
{
	double warm = 30, clear = 0;
};

class Tube
{
public:
	static constexpr int kLatency = 64;

	void Init(const TubeParams& p, double fs, int channels);
	void Reset();
	void Process(double* const* x, int frames, bool linear = false);   // linear: 배음 없이 음색만 (그래프용)
	bool Active() const { return active_; }

private:
	static constexpr int kBlock = 256, kTaps = kLatency / 2;   // kTaps: 거르기 길이 (들어온 샘플 기준 한쪽)
	struct Bq { double b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0; };
	struct Channel
	{
		std::vector<double> up, down;               // 필터 기억
		std::array<std::array<double, 2>, 3> z{};   // 또렷함, 고음 덜기, 끝의 직류 빼기
	};
	static double Run(const Bq& b, std::array<double, 2>& z, double x);
	double Curve(double x) const;
	void Run(Channel& c, double* x, int frames, bool linear);

	bool active_ = false, warm_ = false;
	int factor_ = 1;
	double gain_ = 1, linearGain_ = 1;   // 크기 맞춤
	std::vector<Channel> ch_;
	std::vector<double> fir_, curve_;
	Bq coil_, soft_, end_;
};
}
