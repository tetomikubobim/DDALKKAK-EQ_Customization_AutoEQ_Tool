// 출력 장치의 Windows 볼륨 (dB) 을 지켜봄 — 라우드니스 보정용. COM 이 준비된 스레드(감시 스레드)에서 씀.
#pragma once

#include <windows.h>
#include <endpointvolume.h>
#include <mmdeviceapi.h>

#include <atomic>
#include <string>

namespace ddk
{
class VolumeWatcher : public IAudioEndpointVolumeCallback
{
public:
	~VolumeWatcher() { Stop(); }
	// guid: "{…}" (장치 id 의 뒷부분, 비면 기본 장치). 바뀌면 event 가 켜짐.
	bool Start(const std::wstring& guid, HANDLE event)
	{
		Stop();
		event_ = event;
		IMMDeviceEnumerator* en = nullptr;
		if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator),
				reinterpret_cast<void**>(&en))))
			return false;
		IMMDevice* dev = nullptr;
		HRESULT hr = guid.empty() ? en->GetDefaultAudioEndpoint(eRender, eConsole, &dev)
			: en->GetDevice((L"{0.0.0.00000000}." + guid).c_str(), &dev);
		en->Release();
		if (FAILED(hr) || !dev)
			return false;
		hr = dev->Activate(__uuidof(IAudioEndpointVolume), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&vol_));
		dev->Release();
		if (FAILED(hr))
		{
			vol_ = nullptr;
			return false;
		}
		if (event_)
			vol_->RegisterControlChangeNotify(this);
		return true;
	}
	void Stop()
	{
		if (!vol_)
			return;
		if (event_)
			vol_->UnregisterControlChangeNotify(this);
		vol_->Release();
		vol_ = nullptr;
	}
	bool Active() const { return vol_ != nullptr; }
	bool Read(float& db) const { return vol_ && SUCCEEDED(vol_->GetMasterVolumeLevel(&db)); }

	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		if (iid == __uuidof(IUnknown) || iid == __uuidof(IAudioEndpointVolumeCallback))
		{
			*ppv = this;
			return S_OK;
		}
		*ppv = nullptr;
		return E_NOINTERFACE;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return 2; }   // 수명은 주인이 (Stop 에서 등록을 풀면 더 안 불림)
	STDMETHODIMP_(ULONG) Release() override { return 1; }
	STDMETHODIMP OnNotify(PAUDIO_VOLUME_NOTIFICATION_DATA) override
	{
		SetEvent(event_);
		return S_OK;
	}

private:
	IAudioEndpointVolume* vol_ = nullptr;
	HANDLE event_ = nullptr;
};
}  // namespace ddk
