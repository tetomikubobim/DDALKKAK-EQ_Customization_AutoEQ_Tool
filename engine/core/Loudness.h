// 라우드니스 보정 (LoudnessCorrection): 볼륨을 낮추면 잘 안 들리는 저음 · 초고음을 사람 귀의 등청감 곡선(ISO 226:2003)만큼 되살림.
//   LoudnessCorrection: State 1 ReferenceLevel 80 ReferenceOffset -12 Attenuation 1
// 우리 해석: 볼륨이 ReferenceOffset dB 일 때 소리 크기가 ReferenceLevel phon (= 보정 없음, 기준).
//   그보다 볼륨을 낮추면 모자란 만큼 보정하고, Attenuation (0~1) 은 보정의 세기.
// 올려서 찌그러지지 않게: 저음을 올리는 대신 가장 많이 오르는 곳이 0 dB 가 되도록 전체를 내림 (중고음이 먼저 줄어듦).
#pragma once

#include "Biquad.h"

#include <array>
#include <vector>

namespace ddk
{
class LoudnessTable
{
public:
	static const int kFilters = 4;
	struct Point
	{
		std::array<double, kFilters> gain{};   // 필터 게인 (dB)
		double preamp = 0;                     // 전체 내림 (dB, 0 이하)
	};
	void Build(double referencePhon, double referenceDb, double amount, double fs);
	Point At(double volumeDb) const;
	BiquadCoeffs Design(int k, double gainDb) const;
	double Reference() const { return refDb_; }

private:
	std::vector<double> vol_;     // 오름차순 (볼륨 dB)
	std::vector<Point> pts_;
	double refDb_ = 0, fs_ = 48000;
};

// 등청감 곡선 (ISO 226:2003, 29개 주파수): 크기 phon 의 소리가 같은 크기로 들리는 음압 (dB SPL)
double EqualLoudnessSpl(int band, double phon);
extern const double kIsoFreqs[29];
}  // namespace ddk
