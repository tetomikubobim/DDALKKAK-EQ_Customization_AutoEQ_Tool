// VST3 플러그인 호스트 (Steinberg pluginterfaces 만 사용, 나머지는 직접 구현).
#pragma once

#include "Plugin.h"

namespace ddk
{
class Vst3Plugin : public Plugin
{
public:
	Vst3Plugin();
	~Vst3Plugin() override;

	// path: .vst3 묶음 폴더 또는 그 안의 DLL
	bool Load(const std::wstring& path, std::wstring& err) override;
	bool SetState(const std::vector<uint8_t>& data, std::wstring& err) override;
	bool GetState(std::vector<uint8_t>& data) override;
	bool SetParam(const std::wstring& nameOrId, double normalized, std::wstring& err) override;
	bool Prepare(double sampleRate, int maxFrames, int inChannels, int outChannels, std::wstring& err) override;
	void Process(const float* const* in, float* const* out, int frames) override;
	std::vector<std::wstring> ParamNames() override;
	const wchar_t* Kind() const override { return L"VST3"; }
	bool HasEditor() override;
	bool OpenEditor(void* parent, int& w, int& h) override;
	void CloseEditor() override;

	struct Impl;

private:
	std::unique_ptr<Impl> d_;
};
}  // namespace ddk
