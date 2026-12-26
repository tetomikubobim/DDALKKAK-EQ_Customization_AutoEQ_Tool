// EqualizerAPO 문법 설정 파일 → 처리 순서(Program).
// 장치·단계·샘플레이트가 정해진 상태(Context)에서 한 번 읽어 Program 을 만들고, 엔진이 그걸 실행한다.
#pragma once

#include "Biquad.h"
#include "BassHarmonics.h"
#include "DeEsser.h"
#include "KeyShift.h"
#include "Tube.h"
#include "Vital.h"

#include <string>
#include <vector>

namespace ddk
{
struct Context
{
	std::wstring deviceName;       // 예: "SMSL USB DAC"
	std::wstring connectionName;   // 예: "스피커"
	std::wstring deviceGuid;       // 예: "{8e8788ea-…}"
	std::wstring stage = L"post-mix";   // pre-mix | post-mix | capture
	int inputChannels = 2;
	int outputChannels = 2;
	unsigned channelMask = 0x3;    // KSAUDIO 스피커 마스크 (0 이면 번호만)
	double sampleRate = 48000;
};

struct Diagnostic
{
	enum class Level
	{
		Info,
		Warning,
		Error
	} level = Level::Error;
	std::wstring file;
	int line = 0;
	std::wstring message;
};

struct CopyTerm
{
	int source = -1;        // -1 이면 상수
	double factor = 1.0;    // 상수면 그 값
};

struct CopyAssign
{
	int target = 0;
	std::vector<CopyTerm> terms;
};

struct Op
{
	enum class Kind
	{
		Gain,
		Biquad,
		Iir,
		Delay,
		Copy,
		GraphicEq,
		Convolution,
		MultiConvolution,
		Vst,
		Loudness,      // LoudnessCorrection (볼륨에 따라 바뀜)
		Vital,         // VitalDSP
		Tube,          // 딸깍 진공관
		BassHarmonics, // 작은 스피커용 저음
		DeEsser,
		KeyShift,      // 음정 바꾸기 (노래방). 고른 채널을 같이, 늘 같은 만큼 늦음
		Dither,
		Limiter,       // 안전 리미터 (디더 앞, 모든 채널 같이)
		StemSplit,     // 스템 분리 (맨 앞에만): 장치 채널 = 늦춘 원음, channels = 스템 가상 채널 12개
		Unsupported,   // 아직 구현 안 된 명령 (통과)
	} kind = Kind::Gain;
	std::vector<int> channels;
	double gainDb = 0;
	BiquadSpec spec;
	std::vector<double> b, a;   // IIR
	double delay = 0;           // 샘플 (반올림 후)
	std::vector<CopyAssign> copies;
	std::vector<std::pair<double, double>> nodes;   // GraphicEQ (Hz, dB)
	std::wstring file;          // Convolution · VSTPlugin Library 등
	// VSTPlugin
	std::wstring vstChunk;                                  // ChunkData (base64)
	std::vector<std::pair<std::wstring, double>> vstParams;  // 이름/ID → 0~1
	int vstIn = 0, vstOut = 0;                              // Input/Output 레이아웃 채널 수 (0 = 없음, -1 = Auto)
	std::vector<int> vstInFill, vstOutFill;                 // InputChannels/OutputChannels (채널 번호, -1 = '-')
	bool vstStereoInput = false;
	double loudPhon = 80, loudDb = 0, loudAmount = 1;       // LoudnessCorrection
	VitalParams vital;                                      // VitalDSP
	TubeParams tube;                                        // Tube
	BassHarmonicsParams bassHarmonics;                      // BassHarmonics
	DeEsserParams deEsser;                                  // DeEsser
	double semitones = 0;                                   // KeyShift
	int ditherBits = 0;                                     // Dither
	bool ditherHighPass = false;
	double ceilingDb = 0;                                   // Limiter
	double stemDelayMs = 0;                                 // StemSplit
	bool stemAuto = false;
	std::wstring command;       // 원래 명령 이름
	std::wstring params;        // 원래 인자 (식 펼친 뒤)
	std::wstring source;
	int line = 0;
};

struct Program
{
	std::vector<std::wstring> channelNames;   // 장치 채널 + 가상 채널
	int deviceChannels = 2;
	std::vector<Op> ops;
	bool levelMatch = false;                  // LevelMatch: On — 자동 노멀라이즈 (apo/Level.h, 처리는 EngineHost 가 맨 앞에서)
	std::vector<Diagnostic> diagnostics;
	std::vector<std::wstring> files;          // 읽은 설정 파일 (바뀌면 다시 읽음)
	std::vector<std::wstring> registryKeys;   // readReg* 로 읽은 키
	int errorCount() const;
};

// 스피커 마스크·채널 수로 채널 이름 (마스크 비트 순서, 이름 없는 자리는 번호)
std::vector<std::wstring> ChannelNamesFor(unsigned mask, int count);

// 설정 파일을 읽어 Program 을 만듦. 파일이 없으면 빈 Program (진단에 남김).
Program LoadConfig(const std::wstring& path, const Context& ctx);
// 문자열에서 바로 (테스트용). baseDir 는 Include 기준 폴더.
Program LoadConfigText(const std::wstring& text, const std::wstring& name, const std::wstring& baseDir,
	const Context& ctx);
}  // namespace ddk
