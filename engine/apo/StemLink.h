// 엔진 쪽 스템 연결: 들어온 소리를 DdkStem 에 넘기고, 늦춘 원음 + 같은 자리의 스템을 돌려줌.
#pragma once

#include "../core/Engine.h"
#include "Level.h"
#include "StemShm.h"

#include <windows.h>

#include <string>
#include <vector>

namespace ddk
{
class StemLink
{
public:
	~StemLink() { Close(); }
	// 오디오 스레드 밖에서. 공유 메모리를 만들고 자리를 잡음.
	bool Open(const std::wstring& deviceGuid, double sampleRate, int channels, int maxFrames);
	void Close();
	// 오디오 스레드. in: 인터리브 (frames <= maxFrames). delayMs 0 = 안 씀. out.dry 가 없으면 원음 그대로 쓰라는 뜻.
	// gentle: 길이가 바뀌면 나오는 소리가 조용해질 때까지 예전 길이로 (길어질 때 = 조용한 곳을 그만큼 늘림 → 빠지거나 겹치는 소리 없음)
	// live: 스템을 안 쓰는 동안 나갈 소리 (없으면 in), level: 자동 노멀라이즈 — 늦춘 소리에 그 자리의 크기를 걺 (이미 늦으므로 더 안 늦춤)
	void Step(const float* in, int frames, double delayMs, bool gentle, StemFrame& out, const float* live = nullptr, const LevelStage* level = nullptr);
	int DelayFrames() const { return mix_ > 0 ? static_cast<int>(delay_) : 0; }   // 지금 늦추는 길이

private:
	HANDLE map_ = nullptr;
	StemShm* shm_ = nullptr;
	uint64_t me_ = 0;
	double fs_ = 48000;
	int ch_ = 2, maxFrames_ = 0, fade_ = 1, stemFade_ = 1;
	uint64_t pos_ = 0, gen_ = 0, start_ = 0;
	bool gated_ = false;        // 켠 자리부터 서서히 (스트림 처음부터 켜진 것이면 바로)
	uint32_t delay_ = 0;
	double mix_ = 0, stemGain_ = 0, hush_ = 1;
	uint64_t quietIn_ = 0, quietOut_ = 0;   // 들어온 · 나간 소리가 조용한 지 몇 프레임째
	size_t cap_ = 0;
	std::vector<float> line_;   // 늦춤 줄 [cap][ch]
	std::vector<float> dry_, stems_[kStemChannels];
};
}  // namespace ddk
