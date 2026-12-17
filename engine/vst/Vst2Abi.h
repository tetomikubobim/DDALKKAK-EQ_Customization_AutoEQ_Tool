// VST 2.x 바이너리 인터페이스 — 호스트에 필요한 만큼만, 직접 적은 정의.
// (Steinberg VST2 SDK 나 다른 헤더를 가져오지 않음. 이름은 이 프로젝트 것, 값·배치는 플러그인 DLL 과 맞아야 하는 ABI.)
#pragma once

#include <cstdint>

namespace ddk::v2
{
struct Effect;

using HostCallback = intptr_t(__cdecl*)(Effect* fx, int32_t op, int32_t index, intptr_t value, void* ptr, float opt);
using DispatchFn = intptr_t(__cdecl*)(Effect* fx, int32_t op, int32_t index, intptr_t value, void* ptr, float opt);
using ProcessFn = void(__cdecl*)(Effect* fx, float** in, float** out, int32_t frames);
using ProcessDoubleFn = void(__cdecl*)(Effect* fx, double** in, double** out, int32_t frames);
using SetParamFn = void(__cdecl*)(Effect* fx, int32_t index, float value);
using GetParamFn = float(__cdecl*)(Effect* fx, int32_t index);
using EntryFn = Effect*(__cdecl*)(HostCallback host);

constexpr int32_t kMagic = ('V' << 24) | ('s' << 16) | ('t' << 8) | 'P';

// 플러그인이 돌려주는 구조체 (x64: 8 바이트 정렬)
struct Effect
{
	int32_t magic;
	DispatchFn dispatcher;
	ProcessFn processAccumulating;   // 옛 방식 (안 씀)
	SetParamFn setParameter;
	GetParamFn getParameter;
	int32_t numPrograms;
	int32_t numParams;
	int32_t numInputs;
	int32_t numOutputs;
	int32_t flags;
	intptr_t hostData1;              // 호스트 몫 — 여기에 호스트 객체를 둠
	intptr_t hostData2;
	int32_t initialDelay;
	int32_t oldRealQualities;
	int32_t oldOffQualities;
	float oldIoRatio;
	void* object;
	void* user;
	int32_t uniqueId;
	int32_t version;
	ProcessFn processReplacing;
	ProcessDoubleFn processDoubleReplacing;
	char reserved[56];
};

// flags
constexpr int32_t kFlagHasEditor = 1 << 0;
constexpr int32_t kFlagCanReplacing = 1 << 4;
constexpr int32_t kFlagProgramChunks = 1 << 5;
constexpr int32_t kFlagIsSynth = 1 << 8;

// 플러그인에 보내는 명령 (dispatcher op)
enum Op : int32_t
{
	OpOpen = 0,
	OpClose = 1,
	OpSetProgram = 2,
	OpGetProgram = 3,
	OpGetParamLabel = 6,
	OpGetParamDisplay = 7,
	OpGetParamName = 8,
	OpSetSampleRate = 10,
	OpSetBlockSize = 11,
	OpMainsChanged = 12,     // value 1 = 켬, 0 = 끔
	OpEditGetRect = 13,
	OpEditOpen = 14,
	OpEditClose = 15,
	OpEditIdle = 19,
	OpGetChunk = 23,         // index 0 = 뱅크, 1 = 프로그램. ptr = void** 받기. 돌려준 값 = 크기
	OpSetChunk = 24,         // index 같음, value = 크기, ptr = 데이터
	OpSetSpeakerArrangement = 42,   // value = 입력 배치 포인터, ptr = 출력 배치 포인터
	OpGetEffectName = 45,
	OpGetVendorString = 47,
	OpGetProductString = 48,
	OpCanDo = 51,
	OpGetTailSize = 52,
	OpGetVstVersion = 58,
	OpStartProcess = 71,
	OpStopProcess = 72,
};

// 플러그인이 호스트에 묻는 것 (HostCallback op)
enum HostOp : int32_t
{
	HostAutomate = 0,
	HostVersion = 1,
	HostCurrentId = 2,
	HostIdle = 3,
	HostGetTime = 7,
	HostProcessEvents = 8,
	HostIoChanged = 13,
	HostSizeWindow = 15,
	HostGetSampleRate = 16,
	HostGetBlockSize = 17,
	HostGetInputLatency = 18,
	HostGetOutputLatency = 19,
	HostGetCurrentProcessLevel = 23,
	HostGetAutomationState = 24,
	HostGetVendorString = 32,
	HostGetProductString = 33,
	HostGetVendorVersion = 34,
	HostCanDo = 37,
	HostGetLanguage = 38,
	HostUpdateDisplay = 42,
	HostBeginEdit = 43,
	HostEndEdit = 44,
};

// HostGetTime 이 돌려주는 시간 정보
struct TimeInfo
{
	double samplePos;
	double sampleRate;
	double nanoSeconds;
	double ppqPos;
	double tempo;
	double barStartPos;
	double cycleStartPos;
	double cycleEndPos;
	int32_t timeSigNumerator;
	int32_t timeSigDenominator;
	int32_t smpteOffset;
	int32_t smpteFrameRate;
	int32_t samplesToNextClock;
	int32_t flags;
};
constexpr int32_t kTimePlaying = 1 << 1;
constexpr int32_t kTimePpqValid = 1 << 9;
constexpr int32_t kTimeTempoValid = 1 << 10;
constexpr int32_t kTimeSigValid = 1 << 13;

// 스피커 배치 (OpSetSpeakerArrangement)
struct Speaker
{
	float azimuth;
	float elevation;
	float radius;
	float reserved;
	char name[64];
	int32_t type;
	char future[28];
};
struct SpeakerArrangement
{
	int32_t type;          // -2 = 사용자 정의 (채널 수만 뜻 있음)
	int32_t numChannels;
	Speaker speakers[32];  // 원래 8 칸짜리 가변 배열 — 넉넉히
};
constexpr int32_t kArrangementUser = -2;
constexpr int32_t kArrangementMono = 0;
constexpr int32_t kArrangementStereo = 1;

static_assert(sizeof(Effect) == 192, "VST2 effect layout (x64)");
static_assert(sizeof(Speaker) == 112, "VST2 speaker layout");
}  // namespace ddk::v2
