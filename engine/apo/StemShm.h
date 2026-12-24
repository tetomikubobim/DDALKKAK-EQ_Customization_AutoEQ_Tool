// 스템 분리 (보컬 · 드럼 · 베이스 · 나머지 · 기타 · 피아노): 엔진 ↔ DdkStem.exe 공유 메모리.
// 엔진은 들어온 소리를 in 링에 쓰고, DdkStem 이 GPU 로 나눈 스템을 stem 링의 같은 자리에 써 줌.
// 엔진은 원음을 delayFrames 만큼 늦춰서 그 사이에 도착한 스템과 맞춤. 스템이 없으면 원음만 (늦게 온 조각도 그냥 원음).
// 이름: Global\DDALKKAK_EQ_stem_<장치 id 소문자> (안 되면 Local\ — ASIO · 시험용 일반 프로세스).
// 자리(pos)는 장치 샘플레이트 프레임, gen 이 바뀌면 0 부터 다시. 오디오 스레드는 기다리거나 잠그지 않음.
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

namespace ddk
{
inline constexpr uint32_t kStemMagic = 0x534B4444;   // "DDKS"
inline constexpr uint32_t kStemVersion = 2;
inline constexpr uint32_t kStemRing = 1u << 19;      // 프레임 (48 kHz 에서 10.9초, 192 kHz 에서 2.7초)
inline constexpr int kStemCount = 6;                 // 드럼 · 베이스 · 나머지 · 보컬 · 기타 · 피아노 (모델이 내놓는 차례), 각각 좌우. 네 갈래 모델이면 뒤 둘은 0
inline constexpr int kStemChannels = kStemCount * 2;
inline constexpr double kStemMaxDelay = 6.5;         // 초 (노래방은 가사를 맞추려고 6초)

// 이 샘플레이트에서 늦출 수 있는 가장 긴 프레임 수 (높은 샘플레이트는 링이 짧아서 덜: 96 kHz 4.4초, 192 kHz 2.2초)
inline uint32_t StemMaxFrames(double rate)
{
	const double want = kStemMaxDelay * rate, ring = kStemRing - 100000.0;
	return static_cast<uint32_t>(want < ring ? want : ring);
}

struct StemShm
{
	std::atomic<uint32_t> magic;
	uint32_t version;
	// 엔진이 씀
	std::atomic<uint32_t> sampleRate;
	std::atomic<uint32_t> wanted;       // 설정에 스템이 켜져 있음
	std::atomic<uint32_t> delayFrames;  // 늦추는 길이
	std::atomic<uint32_t> active;       // 지금 늦춘 소리를 내보내는 중
	std::atomic<uint64_t> owner;        // 이 자리를 쓰는 엔진 (같은 장치에 엔진이 둘이면 하나만)
	std::atomic<uint64_t> ownerTick;    // 마지막으로 소리를 처리한 때 (GetTickCount64)
	std::atomic<uint64_t> gen;
	std::atomic<uint64_t> writePos;     // in 을 여기까지 씀
	std::atomic<uint64_t> missed;       // 스템이 늦어서 원음으로 채운 프레임 (켠 뒤 전체)
	// DdkStem 이 씀
	std::atomic<uint64_t> helperTick;
	std::atomic<uint64_t> stemGen;
	std::atomic<uint64_t> stemPos;      // 스템을 여기까지 씀 (stemGen == gen 일 때만 뜻 있음)
	std::atomic<uint32_t> ready;
	uint32_t spare;
	// 앱이 씀 (core/karaoke.py 의 hush): gen 이 hushGen 이면 hushTo 앞의 프레임은 소리 없이 지나감 — 노래방에서 곡을 옮긴 뒤 늦춰 둔 옛 소리
	std::atomic<uint64_t> hushGen;
	std::atomic<uint64_t> hushTo;
	uint32_t pad[1024 - 28];
	float in[2][kStemRing];
	float stem[kStemChannels][kStemRing];
};
static_assert(offsetof(StemShm, in) == 4096, "StemShm layout");
static_assert(std::atomic<uint64_t>::is_always_lock_free, "lock free");
}  // namespace ddk
