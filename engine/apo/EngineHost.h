// 설정 파일을 지켜보다가 바뀌면 새 엔진을 만들어 오디오 스레드에 넘김.
// 오디오 스레드: Process() 만 부름 (할당·잠금·파일 접근 없음). 엔진 교체는 짧은 크로스페이드.
#pragma once

#include "../core/Engine.h"
#include "Level.h"
#include "Meter.h"
#include "Spectrum.h"
#include "StemLink.h"
#include "Volume.h"

#include <windows.h>

#include <atomic>
#include <string>
#include <vector>

namespace ddk
{
class EngineHost
{
public:
	EngineHost();
	~EngineHost();

	// 오디오 스레드 밖에서. 감시 스레드가 첫 엔진을 만듦 — 1.5초 안에 되면 바로 쓰고,
	// 아니면(플러그인이 오래 걸림) 그동안 소리를 그대로 통과시키다 준비되면 바꿈.
	void Start(const Context& ctx, int maxFrames, const std::wstring& configPath);
	void Stop();

	// 오디오 스레드. 인터리브 float, 채널 수는 Start 의 ctx 와 같아야 함.
	void Process(const float* in, float* out, int frames);   // 처리 시간도 잼 (부하 기록)
	// 오디오 스레드. 지금 아무것도 안 바꾸는지 (걸린 게 없음 — 받은 값을 그대로 내보내도 됨)
	bool Transparent() const
	{
		return current_ && current_->Empty() && !current_->LevelMatch() && !level_.Active() && !fading_ && !pending_.load(std::memory_order_relaxed);
	}
	// 입력이 조용한 블록: 남은 꼬리(리버브·BRIR·지연)가 있으면 0 을 넣어 처리하고 true, 없으면 false (그대로 조용히)
	bool ProcessSilent(float* out, int frames);

	// 시험용: 다음 엔진이 준비될 때까지 기다림 (ms). 준비되면 true.
	bool WaitForReload(DWORD timeoutMs);
	int ReloadCount() const { return reloads_.load(); }

private:
	static DWORD WINAPI WatchThread(LPVOID self);
	void Watch();
	Engine* BuildEngine(std::vector<std::wstring>& files, std::vector<std::wstring>& regKeys);       // 실패해도 원음 엔진을 돌려줌
	Engine* BuildEngineImpl(std::vector<std::wstring>& files, std::vector<std::wstring>& regKeys);
	void WriteStatus(const Program& p, const Engine& e);
	void ProcessInner(const float* in, float* out, int frames);
	std::wstring StatusPath(const wchar_t* suffix) const;
	void FlushLoad(bool force);   // 감시 스레드: 모은 처리 시간을 <장치>_<단계>_load.txt 로
	void Retire(Engine* e);
	void CollectRetired();
	void OpenMeter();
	void CloseMeter();
	void Meter(const float* in, const float* out, int frames);   // 오디오 스레드 (in/out 이 없으면 0 으로 떨어뜨림)

	Context ctx_;
	int maxFrames_ = 0;
	int tailLeft_ = 0;   // 조용해진 뒤 더 처리할 프레임
	std::wstring configPath_;

	Engine* current_ = nullptr;      // 오디오 스레드 소유
	Engine* fading_ = nullptr;       // 오디오 스레드 소유 (크로스페이드 중인 이전 엔진)
	int fadePos_ = 0;
	int fadeLen_ = 0;
	std::vector<float> scratch_;     // 이전 엔진 출력

	std::atomic<Engine*> pending_{nullptr};       // 감시 스레드 → 오디오 스레드
	static const int kRetireSlots = 8;
	std::atomic<Engine*> retired_[kRetireSlots];  // 오디오 스레드 → 감시 스레드 (지우기)

	HANDLE thread_ = nullptr;
	HANDLE stop_ = nullptr;
	HANDLE reloaded_ = nullptr;
	HANDLE firstReady_ = nullptr;
	std::atomic<int> reloads_{0};

	// 부하 기록 (오디오 스레드가 relaxed 로 더하고, 감시 스레드가 2초마다 가져가며 비움)
	// 칸 = 블록 처리 시간 / 블록 주기 (1 % 단위, 마지막 칸 = 200 % 이상)
	static const int kLoadBins = 201;
	std::atomic<uint32_t> loadHist_[kLoadBins];
	std::atomic<uint64_t> loadSumUs_{0};
	std::atomic<uint32_t> loadMaxUs_{0};
	std::atomic<uint32_t> loadPeriodUs_{0};
	double qpcToUs_ = 0;
	// 감시 스레드 몫: 켠 뒤 전체
	uint64_t totBlocks_ = 0, totOver_ = 0;
	uint32_t totMaxUs_ = 0;
	ULONGLONG lastFlush_ = 0;
	bool loadWritten_ = false;

	// 라우드니스 보정: 장치 볼륨 (감시 스레드가 씀 → 오디오 스레드가 읽음). 모르면 NaN
	void SetUpVolume(bool wanted);
	void ReadVolume();
	std::atomic<float> volumeDb_;
	VolumeWatcher volume_;
	HANDLE volumeEvent_ = nullptr;

	// 스템 분리: 감시 스레드가 만들어 넘기고, 오디오 스레드만 씀 (Stop 때 지움)
	std::atomic<StemLink*> stems_{nullptr};
	StemFrame stemFrame_;

	// 레벨 미터 (공유 메모리)
	HANDLE meterMap_ = nullptr;
	MeterShm* meter_ = nullptr;
	void OpenControl(const std::wstring& id);
	const float* MatchLevel(const float* in, int frames);   // 오디오 스레드: 재고 · 늦추고 · 크기를 맞춘 입력 (안 쓰면 in 그대로)
	HANDLE ctlMap_ = nullptr;
	CtlShm* ctl_ = nullptr;
	LevelStage level_;
	SpectrumTap spectrum_;                // 오디오 스레드 몫
	float inPeak_[kMeterChannels] = {};   // 오디오 스레드 몫 (블록 전 입력 — 제자리 처리라 먼저 잼)
};
}  // namespace ddk
