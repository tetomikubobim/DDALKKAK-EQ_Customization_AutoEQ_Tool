// 레벨 미터: 오디오 스레드가 블록마다 채널별 피크(입력·출력)를 공유 메모리에 씀 → 앱이 읽어 L/R 막대로.
// 이름: Global\DDALKKAK_EQ_meter_<장치 id 소문자>_<단계> (안 되면 Local\ — 시험용 일반 프로세스).
// 오디오 스레드는 메모리에 쓰기만 (할당·잠금·시스템 호출 없음). 앱은 읽기만.
#pragma once

#include <cstdint>

namespace ddk
{
inline constexpr uint32_t kMeterMagic = 0x4D4B4444;   // "DDKM"
inline constexpr uint32_t kMeterVersion = 3;      // 2: 스펙트럼 (bands), 3: 음량 (level — Level.h)
inline constexpr int kMeterChannels = 8;
inline constexpr int kLevelSlots = 64;                // 0.1초씩
inline constexpr int kMeterBands = 48;                // 로그 간격 대역 (kBandLow ~ kBandHigh)
inline constexpr double kBandLow = 40.0, kBandHigh = 16000.0;

struct MeterShm
{
	uint32_t magic;
	uint32_t version;
	uint32_t channels;      // 장치 채널 (8 넘으면 앞 8개만)
	uint32_t sampleRate;
	uint64_t tick;          // 마지막으로 쓴 때 (GetTickCount64, ms) — 오래되면 소리가 안 남
	float inPeak[kMeterChannels];    // 선형 피크 (1.0 = 0 dBFS), 천천히 떨어짐 (약 12 dB/초)
	float outPeak[kMeterChannels];
	uint32_t clips;         // 출력이 0 dBFS 를 넘은 블록 수 (켠 뒤 전체)
	uint32_t reserved[7];
	uint32_t bandCount;
	uint32_t bandSeq;       // 새로 계산할 때마다 +1
	float bands[kMeterBands];        // 출력의 대역별 진폭 (사인 1.0 = 1.0)
	uint32_t levelSeq;      // 다 잰 0.1초 칸의 수 (마지막 칸 = (levelSeq - 1) % kLevelSlots) — 음량 맞춤이 켜져 있을 때만 늘어남
	float levelGain;        // 지금 걸린 크기 (dB)
	float level[kLevelSlots];        // 들어온 소리의 K 가중 평균 제곱
	float levelPeak[kLevelSlots];    // 그 칸의 피크 (선형)
};
}  // namespace ddk
