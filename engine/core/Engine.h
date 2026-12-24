// Program 을 실행하는 실시간 처리기.
// Build 는 오디오 스레드 밖에서, Process 는 오디오 스레드에서 (할당 없음).
#pragma once

#include "Config.h"

#include <atomic>
#include <map>
#include <memory>
#include <string>
#include <vector>

namespace ddk
{
struct WavData;
// 스템 분리 결과 (apo/StemLink 가 블록마다 채움). dry 가 없으면 원음 그대로.
struct StemFrame
{
	const float* dry = nullptr;        // 늦춘 원음 (인터리브, 장치 채널)
	const float* stems[12] = {};       // 드럼 · 베이스 · 나머지 · 보컬 · 기타 · 피아노 × 좌우
};
class Engine
{
public:
	Engine();
	~Engine();
	Engine(const Engine&) = delete;
	Engine& operator=(const Engine&) = delete;

	// maxFrames: 한 번에 들어올 수 있는 최대 프레임 수
	void Build(const Program& program, double sampleRate, int maxFrames);

	// 인터리브 float 입출력. 입력 채널 수와 장치(출력) 채널 수가 다를 수 있음 (앞에서부터 맞춤).
	// in == out 이어도 됨 (제자리).
	void Process(const float* in, int inChannels, float* out, int outChannels, int frames);
	// 계획된 채널 버퍼(평면 double)로 직접 — 테스트용
	void ProcessPlanar(std::vector<std::vector<double>>& channels, int frames);

	void Reset();
	int ChannelCount() const { return static_cast<int>(names_.size()); }
	int DeviceChannels() const { return deviceChannels_; }
	const std::vector<std::wstring>& Notes() const { return notes_; }   // 아직 처리 안 하는 명령 등
	const std::vector<Diagnostic>& Diagnostics() const { return diags_; }   // IR 파일을 못 읽음 등 (만들 때)
	bool Empty() const { return stages_.empty(); }
	// 입력이 멈춘 뒤에도 소리가 남는 길이 (컨볼루션 꼬리 + 지연 + IIR 울림, 넉넉히). 조용한 블록 처리용.
	int TailFrames() const { return tailFrames_; }

	// 라우드니스 보정이 볼 볼륨 (dB). 값을 바꾸면 부드럽게 따라감. 모르면 NaN → 기준 볼륨으로 봄 (보정 없음).
	void SetVolumeSource(const std::atomic<float>* v) { volume_ = v; }
	void SetVolume(float db) { ownVolume_.store(db, std::memory_order_relaxed); }
	// 그래프를 잴 때 (DdkCheck): 소리 크기에 따라 달라지는 것(Vital DSP 의 저음 컴프레서 · 배음)을 빼고 선형 부분만
	void SetMeasuring(bool on) { measuring_ = on; }
	bool UsesVolume() const { return usesVolume_; }
	bool LevelMatch() const { return levelMatch_; }   // 곡 음량 맞춤 (처리는 EngineHost)
	// 스템 분리가 켜져 있으면 늦출 길이 (ms), 아니면 0. 결과는 SetStemSource 로 받은 곳에서 (한 번에 maxFrames 까지만)
	double StemDelayMs() const { return stemDelayMs_; }
	bool StemAuto() const { return stemAuto_; }   // 길이가 바뀌어도 조용할 때까지 기다렸다 바꿈
	int WarmFrames() const { return warmFrames_; }   // 새로 만들면 이만큼은 아직 소리가 안 나옴 (KeyShift) → 그동안 예전 엔진으로
	void SetStemSource(const StemFrame* f) { stemSource_ = f; }

	struct Stage;

private:
	void RunStages(int frames);
	const WavData* LoadIr(const Op& op, double sampleRate);
	void BuildConvolution(const Op& op, double sampleRate, int maxFrames);
	void BuildVst(const Op& op, double sampleRate, int maxFrames);

	std::vector<std::unique_ptr<Stage>> stages_;
	std::vector<std::wstring> names_;
	std::vector<std::wstring> notes_;
	std::vector<Diagnostic> diags_;
	std::map<std::wstring, std::unique_ptr<WavData>> wavs_;   // Build 동안만 (같은 파일 한 번만 읽음)
	std::vector<std::vector<double>> buf_;   // [채널][프레임]
	int deviceChannels_ = 2;
	int maxFrames_ = 0;
	int tailFrames_ = 0;
	double fs_ = 48000;
	std::atomic<float> ownVolume_;
	const std::atomic<float>* volume_ = &ownVolume_;
	bool usesVolume_ = false;
	bool measuring_ = false;
	double stemDelayMs_ = 0;
	int warmFrames_ = 0;
	bool stemAuto_ = false;
	bool levelMatch_ = false;
	const StemFrame* stemSource_ = nullptr;
};
}  // namespace ddk
