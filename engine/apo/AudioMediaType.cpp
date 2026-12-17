// SDK 의 audiomediatypecrt.lib 는 ATL 을 요구해서, 기본 APO 클래스가 쓰는 함수 둘만 직접 구현함.
#include <windows.h>
#include <mmreg.h>
#include <ks.h>
#include <ksmedia.h>
#include <audiomediatype.h>

#include <cstring>
#include <new>

#ifndef AUDCLNT_E_UNSUPPORTED_FORMAT
#define AUDCLNT_E_UNSUPPORTED_FORMAT ((HRESULT)0x88890008L)
#endif

namespace
{
class MediaType : public IAudioMediaType
{
public:
	explicit MediaType(const WAVEFORMATEX* wf, UINT32 size)
	{
		if (size > sizeof(buf_))
			size = sizeof(buf_);
		std::memcpy(buf_, wf, size);
	}

	STDMETHODIMP QueryInterface(REFIID iid, void** ppv) override
	{
		if (!ppv)
			return E_POINTER;
		if (iid == __uuidof(IUnknown) || iid == __uuidof(IAudioMediaType))
		{
			*ppv = static_cast<IAudioMediaType*>(this);
			AddRef();
			return S_OK;
		}
		*ppv = nullptr;
		return E_NOINTERFACE;
	}
	STDMETHODIMP_(ULONG) AddRef() override { return InterlockedIncrement(&ref_); }
	STDMETHODIMP_(ULONG) Release() override
	{
		LONG r = InterlockedDecrement(&ref_);
		if (r == 0)
			delete this;
		return r;
	}

	STDMETHODIMP IsCompressedFormat(BOOL* compressed) override
	{
		if (!compressed)
			return E_POINTER;
		UNCOMPRESSEDAUDIOFORMAT u;
		*compressed = FAILED(GetUncompressedAudioFormat(&u));
		return S_OK;
	}

	STDMETHODIMP IsEqual(IAudioMediaType* other, DWORD* flags) override
	{
		if (!other || !flags)
			return E_POINTER;
		*flags = 0;
		const WAVEFORMATEX* a = GetAudioFormat();
		const WAVEFORMATEX* b = other->GetAudioFormat();
		if (Subtype(a) == Subtype(b))
			*flags |= AUDIOMEDIATYPE_EQUAL_FORMAT_TYPES;
		if (a->nChannels == b->nChannels && a->nSamplesPerSec == b->nSamplesPerSec &&
			a->wBitsPerSample == b->wBitsPerSample && a->nBlockAlign == b->nBlockAlign)
			*flags |= AUDIOMEDIATYPE_EQUAL_FORMAT_DATA;
		if (a->cbSize == b->cbSize && std::memcmp(a + 1, b + 1, a->cbSize) == 0)
			*flags |= AUDIOMEDIATYPE_EQUAL_FORMAT_USER_DATA;
		return S_OK;
	}

	STDMETHODIMP_(const WAVEFORMATEX*) GetAudioFormat() override
	{
		return reinterpret_cast<const WAVEFORMATEX*>(buf_);
	}

	STDMETHODIMP GetUncompressedAudioFormat(UNCOMPRESSEDAUDIOFORMAT* u) override
	{
		if (!u)
			return E_POINTER;
		const WAVEFORMATEX* wf = GetAudioFormat();
		GUID sub = Subtype(wf);
		if (sub != KSDATAFORMAT_SUBTYPE_PCM && sub != KSDATAFORMAT_SUBTYPE_IEEE_FLOAT)
			return AUDCLNT_E_UNSUPPORTED_FORMAT;
		u->guidFormatType = sub;
		u->dwSamplesPerFrame = wf->nChannels;
		u->dwBytesPerSampleContainer = wf->nChannels ? wf->nBlockAlign / wf->nChannels : 0;
		u->dwValidBitsPerSample = wf->wBitsPerSample;
		u->dwChannelMask = 0;
		if (wf->wFormatTag == WAVE_FORMAT_EXTENSIBLE && wf->cbSize >= 22)
		{
			auto* x = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wf);
			u->dwValidBitsPerSample = x->Samples.wValidBitsPerSample;
			u->dwChannelMask = x->dwChannelMask;
		}
		u->fFramesPerSecond = static_cast<FLOAT>(wf->nSamplesPerSec);
		return S_OK;
	}

private:
	static GUID Subtype(const WAVEFORMATEX* wf)
	{
		if (wf->wFormatTag == WAVE_FORMAT_EXTENSIBLE && wf->cbSize >= 22)
			return reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wf)->SubFormat;
		if (wf->wFormatTag == WAVE_FORMAT_IEEE_FLOAT)
			return KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
		if (wf->wFormatTag == WAVE_FORMAT_PCM)
			return KSDATAFORMAT_SUBTYPE_PCM;
		return GUID_NULL;
	}

	LONG ref_ = 1;
	alignas(8) BYTE buf_[sizeof(WAVEFORMATEXTENSIBLE) + 64] = {};
};
}  // namespace

STDAPI CreateAudioMediaType(const WAVEFORMATEX* wf, UINT32 size, IAudioMediaType** out)
{
	if (!wf || !out)
		return E_POINTER;
	*out = nullptr;
	if (size < sizeof(WAVEFORMATEX) || size < sizeof(WAVEFORMATEX) + wf->cbSize)
		return E_INVALIDARG;
	auto* m = new (std::nothrow) MediaType(wf, size);
	if (!m)
		return E_OUTOFMEMORY;
	*out = m;
	return S_OK;
}

STDAPI CreateAudioMediaTypeFromUncompressedAudioFormat(const UNCOMPRESSEDAUDIOFORMAT* u, IAudioMediaType** out)
{
	if (!u || !out)
		return E_POINTER;
	WAVEFORMATEXTENSIBLE x = {};
	x.Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
	x.Format.nChannels = static_cast<WORD>(u->dwSamplesPerFrame);
	x.Format.nSamplesPerSec = static_cast<DWORD>(u->fFramesPerSecond);
	x.Format.wBitsPerSample = static_cast<WORD>(u->dwBytesPerSampleContainer * 8);
	x.Format.nBlockAlign = static_cast<WORD>(u->dwSamplesPerFrame * u->dwBytesPerSampleContainer);
	x.Format.nAvgBytesPerSec = x.Format.nSamplesPerSec * x.Format.nBlockAlign;
	x.Format.cbSize = sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX);
	x.Samples.wValidBitsPerSample = static_cast<WORD>(u->dwValidBitsPerSample);
	x.dwChannelMask = u->dwChannelMask;
	x.SubFormat = u->guidFormatType;
	return CreateAudioMediaType(&x.Format, sizeof(x), out);
}
