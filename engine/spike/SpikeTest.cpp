// 시스템에 등록하지 않고 DLL 을 직접 불러 APO 동작을 확인하는 시험.
// 순서: 클래스 팩토리 → 인스턴스 → Initialize → 형식 확인 → LockForProcess → APOProcess (게인 확인)
#include <windows.h>
#include <mmreg.h>
#include <ks.h>
#include <ksmedia.h>
#include <audioenginebaseapo.h>
#include <audiomediatype.h>

#include <cmath>
#include <cstdio>

typedef HRESULT(STDAPICALLTYPE* GetClassObjectFn)(REFCLSID, REFIID, void**);

static const CLSID CLSID_SpikePostMix =
	{0x720ac5bb, 0x21d6, 0x4e6d, {0xbe, 0x02, 0xef, 0xeb, 0xbf, 0x64, 0xb9, 0xf6}};

#define CHECK(x)                                                                 \
	do                                                                           \
	{                                                                            \
		HRESULT _hr = (x);                                                       \
		if (FAILED(_hr))                                                         \
		{                                                                        \
			std::printf("FAIL %s -> 0x%08lx\n", #x, static_cast<unsigned long>(_hr)); \
			return 1;                                                            \
		}                                                                        \
	} while (0)

int wmain(int argc, wchar_t** argv)
{
	const wchar_t* dll = argc > 1 ? argv[1] : L"out\\DdalkkakSpikeApo.dll";
	CHECK(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
	HMODULE m = LoadLibraryW(dll);
	if (!m)
	{
		std::printf("FAIL LoadLibrary %lu\n", GetLastError());
		return 1;
	}
	auto get = reinterpret_cast<GetClassObjectFn>(GetProcAddress(m, "DllGetClassObject"));
	IClassFactory* f = nullptr;
	CHECK(get(CLSID_SpikePostMix, __uuidof(IClassFactory), reinterpret_cast<void**>(&f)));
	IAudioProcessingObject* apo = nullptr;
	CHECK(f->CreateInstance(nullptr, __uuidof(IAudioProcessingObject), reinterpret_cast<void**>(&apo)));
	f->Release();

	APOInitSystemEffects2 init = {};
	init.APOInit.cbSize = sizeof(init);
	init.APOInit.clsid = CLSID_SpikePostMix;
	CHECK(apo->Initialize(sizeof(init), reinterpret_cast<BYTE*>(&init)));

	UNCOMPRESSEDAUDIOFORMAT u = {};
	u.guidFormatType = KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
	u.dwSamplesPerFrame = 2;
	u.dwBytesPerSampleContainer = 4;
	u.dwValidBitsPerSample = 32;
	u.fFramesPerSecond = 48000.0f;
	u.dwChannelMask = KSAUDIO_SPEAKER_STEREO;
	IAudioMediaType* mt = nullptr;
	CHECK(CreateAudioMediaTypeFromUncompressedAudioFormat(&u, &mt));

	IAudioMediaType* supported = nullptr;
	CHECK(apo->IsInputFormatSupported(nullptr, mt, &supported));
	if (supported)
		supported->Release();

	const UINT32 frames = 480;
	static float inBuf[frames * 2], outBuf[frames * 2];
	for (UINT32 i = 0; i < frames * 2; i++)
		inBuf[i] = 0.5f;

	APO_CONNECTION_DESCRIPTOR ind = {}, outd = {};
	ind.Type = APO_CONNECTION_BUFFER_TYPE_EXTERNAL;
	ind.pBuffer = reinterpret_cast<UINT_PTR>(inBuf);
	ind.u32MaxFrameCount = frames;
	ind.pFormat = mt;
	ind.u32Signature = APO_CONNECTION_DESCRIPTOR_SIGNATURE;
	outd = ind;
	outd.pBuffer = reinterpret_cast<UINT_PTR>(outBuf);
	APO_CONNECTION_DESCRIPTOR* inArr[1] = {&ind};
	APO_CONNECTION_DESCRIPTOR* outArr[1] = {&outd};

	IAudioProcessingObjectConfiguration* cfg = nullptr;
	CHECK(apo->QueryInterface(__uuidof(IAudioProcessingObjectConfiguration), reinterpret_cast<void**>(&cfg)));
	CHECK(cfg->LockForProcess(1, inArr, 1, outArr));

	IAudioProcessingObjectRT* rt = nullptr;
	CHECK(apo->QueryInterface(__uuidof(IAudioProcessingObjectRT), reinterpret_cast<void**>(&rt)));
	APO_CONNECTION_PROPERTY ip = {}, op = {};
	ip.pBuffer = reinterpret_cast<UINT_PTR>(inBuf);
	ip.u32ValidFrameCount = frames;
	ip.u32BufferFlags = BUFFER_VALID;
	ip.u32Signature = APO_CONNECTION_PROPERTY_SIGNATURE;
	op = ip;
	op.pBuffer = reinterpret_cast<UINT_PTR>(outBuf);
	APO_CONNECTION_PROPERTY* ipArr[1] = {&ip};
	APO_CONNECTION_PROPERTY* opArr[1] = {&op};
	rt->APOProcess(1, ipArr, 1, opArr);

	const float expect = 0.5f * std::pow(10.0f, -6.0f / 20.0f);
	bool ok = std::fabs(outBuf[0] - expect) < 1e-4f && std::fabs(outBuf[frames * 2 - 1] - expect) < 1e-4f &&
		op.u32BufferFlags == BUFFER_VALID && op.u32ValidFrameCount == frames;
	std::printf("out[0]=%.6f expect=%.6f flags=%u -> %s\n", outBuf[0], expect, op.u32BufferFlags, ok ? "OK" : "FAIL");

	CHECK(cfg->UnlockForProcess());
	rt->Release();
	cfg->Release();
	mt->Release();
	apo->Release();
	std::printf("unload: %s\n", reinterpret_cast<HRESULT(STDAPICALLTYPE*)()>(GetProcAddress(m, "DllCanUnloadNow"))() == S_OK ? "OK" : "FAIL");
	return ok ? 0 : 1;
}
