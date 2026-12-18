// 플러그인 공통 틀 (VST3 · VST2). 불러오기·준비는 오디오 스레드 밖에서, Process 는 오디오 스레드에서.
// 플러그인이 예외(접근 위반 · 스택 넘침 등)를 내면 그 플러그인은 꺼지고 소리는 통과 (오디오 서비스가 죽지 않게).
// 플러그인을 부르는 곳은 모두 PluginGuard.h 의 GuardedCall 을 거침 (스택 여유 · 계산 설정 되돌리기 · 기록).
#pragma once

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace ddk
{
class Plugin
{
public:
	virtual ~Plugin() = default;
	Plugin() = default;
	Plugin(const Plugin&) = delete;
	Plugin& operator=(const Plugin&) = delete;

	virtual bool Load(const std::wstring& path, std::wstring& err) = 0;
	// 저장된 상태 (ChunkData). VST3 = IComponent 상태, VST2 = 칭크(뱅크)
	virtual bool SetState(const std::vector<uint8_t>& data, std::wstring& err) = 0;
	virtual bool GetState(std::vector<uint8_t>& data) = 0;
	// 이름(대소문자 무시) 또는 번호로 파라미터 (0~1). VST3 은 ID, VST2 는 순번.
	virtual bool SetParam(const std::wstring& nameOrId, double normalized, std::wstring& err) = 0;
	// 입출력 채널 수 (0 = 플러그인 기본). 플러그인이 그 수를 받지 않으면 false.
	virtual bool Prepare(double sampleRate, int maxFrames, int inChannels, int outChannels, std::wstring& err) = 0;
	virtual void Process(const float* const* in, float* const* out, int frames) = 0;
	virtual std::vector<std::wstring> ParamNames() = 0;   // "id\t이름"
	virtual const wchar_t* Kind() const = 0;

	// 편집 창 (엔진 밖 도구에서만, 창 스레드에서). parent = HWND, 크기는 픽셀.
	virtual bool HasEditor() { return false; }
	virtual bool OpenEditor(void* /*parent*/, int& /*w*/, int& /*h*/) { return false; }
	virtual void CloseEditor() {}
	virtual void EditorIdle() {}
	std::function<void(int, int)> onResize;   // 플러그인이 창 크기를 바꾸려 할 때 (w, h)

	int InChannels() const { return inCh_; }
	int OutChannels() const { return outCh_; }
	int Latency() const { return latency_; }
	bool Failed() const { return failed_; }
	// 터진 적이 있음: 다시 부르지 않고, 지울 때도 플러그인 코드를 안 부름 (DLL 도 안 내림 — 망가진 코드라)
	bool Crashed() const { return crashed_; }
	void MarkCrashed() { failed_ = crashed_ = true; }
	const std::wstring& Name() const { return name_; }

protected:
	void PassThrough(const float* const* in, float* const* out, int frames);
	int inCh_ = 0, outCh_ = 0, latency_ = 0;
	bool failed_ = false;
	bool crashed_ = false;
	std::wstring name_;
};

// 경로로 종류를 골라 불러옴: .vst3 (묶음 폴더·안쪽 파일) → VST3, 그 밖 DLL → VST2
std::unique_ptr<Plugin> OpenPlugin(const std::wstring& path, std::wstring& err);

// 레이아웃 이름 (Mono Stereo 4.0 4.1 5.0 5.1 6.1 7.1 7.1.2 7.1.4 13.1) → 채널 수, 모르면 0. "Auto" 는 -1.
int VstLayoutChannels(const std::wstring& name);

bool Base64Decode(const std::wstring& text, std::vector<uint8_t>& out);
std::wstring Base64Encode(const std::vector<uint8_t>& data);
}  // namespace ddk
