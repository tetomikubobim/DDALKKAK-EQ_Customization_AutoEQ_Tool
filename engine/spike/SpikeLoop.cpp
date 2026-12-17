// 장치에 1 kHz 톤(-20 dBFS)을 내보내면서 같은 장치를 루프백으로 녹음해 크기를 잼.
//   SpikeLoop <endpoint-id>      예: {e6e3c705-a659-44ce-a5f6-c08d55621003}
// APO 를 걸기 전후로 돌려서 차이가 -6 dB 인지 봄. (가상 케이블에 걸면 귀에는 안 들림)
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <ksmedia.h>

#include <cmath>
#include <cstdio>
#include <string>
#include <vector>

#define CHECK(x)                                                                    \
	do                                                                              \
	{                                                                               \
		HRESULT _hr = (x);                                                          \
		if (FAILED(_hr))                                                            \
		{                                                                           \
			std::printf("FAIL %s -> 0x%08lx\n", #x, static_cast<unsigned long>(_hr)); \
			return 1;                                                               \
		}                                                                           \
	} while (0)

static bool IsFloat(const WAVEFORMATEX* wf)
{
	if (wf->wFormatTag == WAVE_FORMAT_IEEE_FLOAT)
		return true;
	return wf->wFormatTag == WAVE_FORMAT_EXTENSIBLE &&
		reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wf)->SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
}

int wmain(int argc, wchar_t** argv)
{
	if (argc < 2)
	{
		std::printf("usage: SpikeLoop <endpoint-id>\n");
		return 2;
	}
	std::wstring id = L"{0.0.0.00000000}.";
	id += argv[1];
	CHECK(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
	IMMDeviceEnumerator* en = nullptr;
	CHECK(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator),
		reinterpret_cast<void**>(&en)));
	IMMDevice* dev = nullptr;
	CHECK(en->GetDevice(id.c_str(), &dev));

	IAudioClient *rc = nullptr, *cc = nullptr;
	CHECK(dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&rc)));
	CHECK(dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&cc)));
	WAVEFORMATEX* wf = nullptr;
	CHECK(rc->GetMixFormat(&wf));
	if (!IsFloat(wf))
	{
		std::printf("FAIL mix format is not float\n");
		return 1;
	}
	const int ch = wf->nChannels;
	const double fs = wf->nSamplesPerSec;
	const REFERENCE_TIME buf = 2000000;   // 200 ms
	CHECK(rc->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, buf, 0, wf, nullptr));
	CHECK(cc->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, buf, 0, wf, nullptr));
	IAudioRenderClient* r = nullptr;
	IAudioCaptureClient* c = nullptr;
	CHECK(rc->GetService(__uuidof(IAudioRenderClient), reinterpret_cast<void**>(&r)));
	CHECK(cc->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&c)));
	UINT32 total = 0;
	CHECK(rc->GetBufferSize(&total));

	const double amp = std::pow(10.0, -20.0 / 20.0), w = 2.0 * 3.14159265358979 * 1000.0 / fs;
	unsigned long long phase = 0;
	std::vector<float> got;
	CHECK(cc->Start());
	CHECK(rc->Start());
	const DWORD t0 = GetTickCount();
	while (GetTickCount() - t0 < 2500)
	{
		UINT32 pad = 0;
		rc->GetCurrentPadding(&pad);
		UINT32 n = total - pad;
		BYTE* p = nullptr;
		if (n && SUCCEEDED(r->GetBuffer(n, &p)))
		{
			float* f = reinterpret_cast<float*>(p);
			for (UINT32 i = 0; i < n; i++, phase++)
			{
				float v = static_cast<float>(amp * std::sin(w * static_cast<double>(phase)));
				for (int k = 0; k < ch; k++)
					f[i * ch + k] = v;
			}
			r->ReleaseBuffer(n, 0);
		}
		UINT32 packet = 0;
		while (SUCCEEDED(c->GetNextPacketSize(&packet)) && packet)
		{
			BYTE* d = nullptr;
			UINT32 frames = 0;
			DWORD flags = 0;
			if (FAILED(c->GetBuffer(&d, &frames, &flags, nullptr, nullptr)))
				break;
			const float* f = reinterpret_cast<const float*>(d);
			for (UINT32 i = 0; i < frames; i++)
				got.push_back((flags & AUDCLNT_BUFFERFLAGS_SILENT) ? 0.0f : f[i * ch]);
			c->ReleaseBuffer(frames);
		}
		Sleep(10);
	}
	rc->Stop();
	cc->Stop();

	// 앞 1초는 버리고(시작 과도음) 그 뒤 1초의 RMS
	size_t start = static_cast<size_t>(fs), len = static_cast<size_t>(fs);
	if (got.size() < start + len)
	{
		std::printf("FAIL captured only %zu frames\n", got.size());
		return 1;
	}
	double s = 0;
	for (size_t i = start; i < start + len; i++)
		s += static_cast<double>(got[i]) * got[i];
	double rms = std::sqrt(s / static_cast<double>(len));
	double db = 20.0 * std::log10(rms * std::sqrt(2.0) + 1e-12);   // 사인 피크 기준 dBFS
	std::printf("rate=%.0f ch=%d level=%.2f dBFS (sent -20.00)\n", fs, ch, db);
	return 0;
}
