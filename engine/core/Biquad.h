// 바이쿼드 설계 (RBJ Audio EQ Cookbook) — docs/engine/apo_compat.md 의 Filter 규칙.
#pragma once

#include <string>
#include <vector>

namespace ddk
{
enum class FilterType
{
	Peaking,
	LowPass,
	HighPass,
	BandPass,
	LowShelf,
	HighShelf,
	Notch,
	AllPass,
};

enum class WidthKind
{
	Q,
	Bandwidth,   // 옥타브
	Slope,       // 셸프 S (1 = 12 dB/oct)
};

struct BiquadSpec
{
	FilterType type = FilterType::Peaking;
	double fc = 1000;
	double gainDb = 0;
	double width = 0.7071;
	WidthKind widthKind = WidthKind::Q;
	bool cornerFreq = false;   // LS/HS: Fc 가 모서리 주파수
	int order = 2;             // AP 만 1 가능
};

struct BiquadCoeffs   // a0 = 1 로 정규화
{
	double b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0;
	bool passThrough = false;   // 불안정·무한대 → 통과
};

BiquadCoeffs DesignBiquad(const BiquadSpec& spec, double fs);
// 주파수 응답 (dB) — 테스트·미리보기용
double BiquadResponseDb(const BiquadCoeffs& c, double f, double fs);

// 필터 줄 해석 ("ON PK Fc 1000 Hz Gain -3 dB Q 1.41"). IIR 은 따로.
// 성공하면 true. OFF 면 true + off=true. 실패하면 false + error.
bool ParseFilterLine(const std::wstring& params, BiquadSpec& out, bool& off, bool& isIir,
	std::vector<double>& iirB, std::vector<double>& iirA, std::wstring& error);

// 바이쿼드 여러 채널 처리기 (TDF-II, double)
class BiquadChain
{
public:
	void Set(const std::vector<BiquadCoeffs>& sections, int channels);
	void Reset();
	// x: 채널 하나의 샘플 n 개 (제자리 처리)
	void Process(int channel, double* x, int n);

private:
	std::vector<BiquadCoeffs> sec_;
	std::vector<double> z_;   // [ch][sec][2]
	int channels_ = 0;
};

// 임의 차수 IIR (Direct form II transposed)
class IirFilter
{
public:
	void Set(const std::vector<double>& b, const std::vector<double>& a, int channels);
	void Process(int channel, double* x, int n);

private:
	std::vector<double> b_, a_, z_;
	int order_ = 0;
	int channels_ = 0;
};
}  // namespace ddk
