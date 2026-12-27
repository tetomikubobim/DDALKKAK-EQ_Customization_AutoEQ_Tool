// 지연 없는 분할 컨볼루션 (overlap-save, 여러 단 분할).
// 앞부분(머리): 장치 주기 크기의 균일 분할. 호출마다 블록 크기가 달라도 정확 — 지금 블록의 앞부분만 채운 채로
// 첫 분할을 다시 계산하고, 나머지 분할의 합은 블록이 찰 때 한 번만 계산해 둠.
// 뒷부분: 4배씩 커지는 분할 단 (최대 4096). 단 i 는 IR 의 [2·S_i, 2·S_{i+1}) 를 맡고, 블록이 차면 그 계산을
// 다음 S_i 샘플 동안 나눠 하고 그다음 S_i 샘플에 내보냄 (지연 2·S_i ≤ IR 안 위치라 전체로는 지연 없음,
// 한 호출에 일이 몰리지 않음).
#pragma once

#include "Fft.h"

#include <complex>
#include <memory>
#include <string>
#include <vector>

namespace ddk
{
class Convolver
{
public:
	// ir: 임펄스 응답, block: 분할 크기 (2의 거듭제곱 권장, 보통 장치 주기 이상)
	void Init(const std::vector<double>& ir, int block);
	void Process(double* x, int frames);   // 제자리
	void Reset();
	bool Empty() const { return parts_ == 0; }

	struct Level;   // 뒷부분 단 (Convolver.cpp)
	Convolver();
	~Convolver();
	Convolver(Convolver&&) noexcept;
	Convolver& operator=(Convolver&&) noexcept;

private:
	void Segment(double* x, int n);
	std::vector<std::unique_ptr<Level>> levels_;
	std::vector<double> dry_;   // 머리가 제자리로 바꾸기 전 입력 (뒷단용)

	int B_ = 0, N_ = 0, parts_ = 0, bins_ = 0;
	RealFft fft_;
	std::vector<std::vector<std::complex<double>>> H_;     // 분할별 스펙트럼
	std::vector<std::vector<std::complex<double>>> fdl_;   // 지난 블록 입력 스펙트럼 (고리)
	int head_ = 0;                                         // fdl_ 에서 가장 최근 완성 블록
	std::vector<std::complex<double>> acc_, X_, Y_;
	std::vector<double> win_, out_;                        // win_: [이전 블록 | 지금 블록]
	int pos_ = 0;                                          // 지금 블록에 채운 샘플 수
};

// ---------- 임펄스 응답 준비 ----------
struct WavData
{
	int channels = 0;
	double sampleRate = 0;
	std::vector<std::vector<double>> data;   // [채널][샘플]
};

// WAV 읽기 (PCM 16/24/32, float 32/64, EXTENSIBLE). 실패하면 false + err.
bool ReadWav(const std::wstring& path, WavData& out, std::wstring& err);

// 끝의 조용한 부분 (모든 채널이 최대치보다 140 dB 아래) 잘라냄. 잘린 샘플 수.
int TrimSilentTail(WavData& w, double belowDb = 140.0);

// 샘플레이트 바꾸기 (임펄스 응답용, 카이저 창 sinc, 반폭 48 샘플). 크기는 비율만큼 바뀜.
// 보통(직선위상)은 지연이 없는 대신, IR 이 0번 샘플 가까이에서 바로 시작하면 sinc 앞쪽이 잘려 작아지고 음색이 바뀜
// (48k → 96k 에서 -1 ~ -6 dB). 그럴 때는 minPhase: 같은 크기 응답의 최소위상 필터라 앞이 안 잘림 (대신 0.08 ms 안쪽으로 늦음).
// (EqualizerAPO 는 샘플레이트가 다르면 아예 안 씀)
std::vector<double> ResampleIr(const std::vector<double>& x, double from, double to, bool minPhase = false);
// 직선위상으로 바꾸면 앞이 잘려 소리가 달라지는지 (한 채널이라도 잘리는 에너지가 -50 dB 를 넘으면)
bool ResampleCutsStart(const WavData& w, double to);

// GraphicEQ 마디 (Hz, dB) → 최소위상 FIR (taps 개). 로그 주파수에서 dB 선형 보간, 범위 밖은 끝값.
std::vector<double> GraphicEqFir(const std::vector<std::pair<double, double>>& nodes, double fs, int taps = 16384);
// 같은 보간으로 주파수 f 에서의 dB (테스트·미리 보기용)
double GraphicEqDb(const std::vector<std::pair<double, double>>& nodes, double f);
}  // namespace ddk
