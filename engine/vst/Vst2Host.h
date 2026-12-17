// VST2 플러그인 호스트 (ABI 는 Vst2Abi.h — 직접 적은 정의).
#pragma once

#include "Plugin.h"

namespace ddk
{
class Vst2Plugin : public Plugin
{
public:
	Vst2Plugin();
	~Vst2Plugin() override;

	bool Load(const std::wstring& path, std::wstring& err) override;
	bool SetState(const std::vector<uint8_t>& data, std::wstring& err) override;
	bool GetState(std::vector<uint8_t>& data) override;
	bool SetParam(const std::wstring& nameOrIndex, double normalized, std::wstring& err) override;
	bool Prepare(double sampleRate, int maxFrames, int inChannels, int outChannels, std::wstring& err) override;
	void Process(const float* const* in, float* const* out, int frames) override;
	std::vector<std::wstring> ParamNames() override;
	const wchar_t* Kind() const override { return L"VST2"; }
	bool HasEditor() override;
	bool OpenEditor(void* parent, int& w, int& h) override;
	void CloseEditor() override;
	void EditorIdle() override;

	struct Impl;

private:
	std::unique_ptr<Impl> d_;
};
}  // namespace ddk
