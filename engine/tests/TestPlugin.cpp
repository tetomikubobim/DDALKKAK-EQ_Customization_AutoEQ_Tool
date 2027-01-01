// 엔진 테스트용 작은 VST3 플러그인 (DdkTestGain.vst3).
// 출력 칸 c = 입력 칸 (c % 입력 수) × 게인. 게인 = 파라미터 "Gain"(ID 7) × 2, 상태 = [float 게인][int32 모드].
// 모드 1 이면 처리 중에 일부러 접근 위반을 냄 (호스트의 안전장치 시험).
#include "pluginterfaces/base/ibstream.h"
#include "pluginterfaces/base/ipluginbase.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivsteditcontroller.h"
#include "pluginterfaces/vst/ivstparameterchanges.h"

#include <windows.h>
#pragma comment(lib, "user32.lib")

#include <xmmintrin.h>

#include <atomic>
#include <cstdlib>
#include <cstring>

// 시험용 고장 (mode): 1 = 접근 위반, 2 = 스택 넘침, 3 = CPU 계산 설정(MXCSR)을 바꿔 놓고 안 돌려놓음, 4 = 준비(setActive)에서 터짐,
// 5 = 필터를 뒤에서 늦게 불러오는 플러그인 흉내 (처음 소리가 들어온 뒤 0.7초 동안 무음)
#pragma warning(disable : 4717)   // 2 는 일부러 끝없이 부름
static int Recurse(int n)
{
	volatile char pad[2048];
	pad[0] = static_cast<char>(n);
	return Recurse(n + 1) + pad[0];
}
static void Misbehave(int mode)
{
	if (mode == 1)
	{
		volatile int* z = nullptr;
		*z = 1;
	}
	else if (mode == 2)
		Recurse(0);
	else if (mode == 3)
		_mm_setcsr((_mm_getcsr() & ~0x8040u) | 0x6000u);   // 아주 작은 수 처리 끔 + 반올림을 0 쪽으로
}

using namespace Steinberg;
using namespace Steinberg::Vst;

static const TUID kCompCid = INLINE_UID(0x1D1D1D1D, 0x2B2B2B2B, 0x3C3C3C3C, 0x4E4E4E4E);
static const TUID kCtrlCid = INLINE_UID(0x5F5F5F5F, 0x6A6A6A6A, 0x7B7B7B7B, 0x8C8C8C8C);
static const ParamID kGainId = 7;

#define QI(I)                                     \
	if (FUnknownPrivate::iidEqual(_iid, I::iid))  \
	{                                             \
		addRef();                                 \
		*obj = static_cast<I*>(this);             \
		return kResultOk;                         \
	}

class Comp : public IComponent, public IAudioProcessor
{
public:
	std::atomic<uint32> refs{1};
	float gain = 1.0f;
	int32 mode = 0;
	ULONGLONG first = 0;
	int32 nin = 2, nout = 2;
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		QI(IComponent)
		QI(IAudioProcessor)
		if (FUnknownPrivate::iidEqual(_iid, IPluginBase::iid) || FUnknownPrivate::iidEqual(_iid, FUnknown::iid))
		{
			addRef();
			*obj = static_cast<IComponent*>(this);
			return kResultOk;
		}
		*obj = nullptr;
		return kNoInterface;
	}
	uint32 PLUGIN_API addRef() override { return ++refs; }
	uint32 PLUGIN_API release() override
	{
		uint32 r = --refs;
		if (!r)
			delete this;
		return r;
	}
	tresult PLUGIN_API initialize(FUnknown*) override
	{
		wchar_t tv[8];
		if (GetEnvironmentVariableW(L"DDK_TEST_TIMER", tv, 8) > 0)   // 화면 갱신용 타이머를 쓰는 플러그인 흉내
			SetTimer(nullptr, 0, 50, nullptr);
		// 시험용: 불러오기가 오래 걸리는 플러그인 흉내
		char v[32];
		size_t n = 0;
		if (getenv_s(&n, v, "DDK_TEST_SLOW_MS") == 0 && n > 0)
			Sleep(static_cast<DWORD>(atoi(v)));
		return kResultOk;
	}
	tresult PLUGIN_API terminate() override { return kResultOk; }
	tresult PLUGIN_API getControllerClassId(TUID cid) override
	{
		memcpy(cid, kCtrlCid, sizeof(TUID));
		return kResultOk;
	}
	tresult PLUGIN_API setIoMode(IoMode) override { return kResultOk; }
	int32 PLUGIN_API getBusCount(MediaType type, BusDirection) override { return type == kAudio ? 1 : 0; }
	tresult PLUGIN_API getBusInfo(MediaType type, BusDirection dir, int32 index, BusInfo& bus) override
	{
		if (type != kAudio || index != 0)
			return kInvalidArgument;
		memset(&bus, 0, sizeof(bus));
		bus.mediaType = kAudio;
		bus.direction = dir;
		bus.channelCount = dir == kInput ? nin : nout;
		bus.busType = kMain;
		bus.flags = BusInfo::kDefaultActive;
		return kResultOk;
	}
	tresult PLUGIN_API getRoutingInfo(RoutingInfo&, RoutingInfo&) override { return kNotImplemented; }
	tresult PLUGIN_API activateBus(MediaType, BusDirection, int32, TBool) override { return kResultOk; }
	tresult PLUGIN_API setActive(TBool on) override
	{
		if (on && mode == 4)
			Misbehave(1);
		return kResultOk;
	}
	tresult PLUGIN_API setState(IBStream* s) override
	{
		int32 got = 0;
		float g;
		if (s->read(&g, 4, &got) != kResultOk || got != 4)
			return kResultFalse;
		gain = g;
		int32 m = 0;
		if (s->read(&m, 4, &got) == kResultOk && got == 4)
			mode = m;
		return kResultOk;
	}
	tresult PLUGIN_API getState(IBStream* s) override
	{
		s->write(&gain, 4, nullptr);
		s->write(&mode, 4, nullptr);
		return kResultOk;
	}
	tresult PLUGIN_API setBusArrangements(SpeakerArrangement* ins, int32 ni, SpeakerArrangement* outs, int32 no) override
	{
		auto count = [](SpeakerArrangement a) {
			int n = 0;
			for (; a; a &= a - 1)
				n++;
			return n;
		};
		if (ni != 1 || no != 1 || count(ins[0]) < 1 || count(ins[0]) > 8 || count(outs[0]) > 16)
			return kResultFalse;
		nin = count(ins[0]);
		nout = count(outs[0]);
		return kResultOk;
	}
	tresult PLUGIN_API getBusArrangement(BusDirection dir, int32 index, SpeakerArrangement& arr) override
	{
		if (index != 0)
			return kInvalidArgument;
		int n = dir == kInput ? nin : nout;
		arr = 0;
		for (int i = 0; i < n; i++)
			arr |= static_cast<SpeakerArrangement>(1) << i;
		return kResultOk;
	}
	tresult PLUGIN_API canProcessSampleSize(int32 s) override { return s == kSample32 ? kResultOk : kResultFalse; }
	uint32 PLUGIN_API getLatencySamples() override { return 3; }
	tresult PLUGIN_API setupProcessing(ProcessSetup&) override { return kResultOk; }
	tresult PLUGIN_API setProcessing(TBool) override { return kResultOk; }
	tresult PLUGIN_API process(ProcessData& d) override
	{
		if (d.inputParameterChanges)
			for (int32 i = 0; i < d.inputParameterChanges->getParameterCount(); i++)
			{
				IParamValueQueue* q = d.inputParameterChanges->getParameterData(i);
				int32 off;
				ParamValue v;
				if (q && q->getParameterId() == kGainId && q->getPoint(q->getPointCount() - 1, off, v) == kResultOk)
					gain = static_cast<float>(v * 2.0);
			}
		Misbehave(mode);
		if (d.numInputs < 1 || d.numOutputs < 1)
			return kResultOk;
		AudioBusBuffers& in = d.inputs[0];
		AudioBusBuffers& out = d.outputs[0];
		if (!first)
			first = GetTickCount64();
		const float g = mode == 5 && GetTickCount64() - first < 700 ? 0.0f : gain;
		for (int32 c = 0; c < out.numChannels; c++)
		{
			const float* x = in.channelBuffers32[c % in.numChannels];
			float* y = out.channelBuffers32[c];
			for (int32 i = 0; i < d.numSamples; i++)
				y[i] = x[i] * g;
		}
		return kResultOk;
	}
	uint32 PLUGIN_API getTailSamples() override { return 0; }
};

class Ctrl : public IEditController
{
public:
	std::atomic<uint32> refs{1};
	double norm = 0.5;
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		QI(IEditController)
		if (FUnknownPrivate::iidEqual(_iid, IPluginBase::iid) || FUnknownPrivate::iidEqual(_iid, FUnknown::iid))
		{
			addRef();
			*obj = static_cast<IEditController*>(this);
			return kResultOk;
		}
		*obj = nullptr;
		return kNoInterface;
	}
	uint32 PLUGIN_API addRef() override { return ++refs; }
	uint32 PLUGIN_API release() override
	{
		uint32 r = --refs;
		if (!r)
			delete this;
		return r;
	}
	tresult PLUGIN_API initialize(FUnknown*) override { return kResultOk; }
	tresult PLUGIN_API terminate() override { return kResultOk; }
	tresult PLUGIN_API setComponentState(IBStream* s) override
	{
		float g;
		int32 got = 0;
		if (s->read(&g, 4, &got) == kResultOk && got == 4)
			norm = g / 2.0;
		return kResultOk;
	}
	tresult PLUGIN_API setState(IBStream*) override { return kResultOk; }
	tresult PLUGIN_API getState(IBStream*) override { return kResultOk; }
	int32 PLUGIN_API getParameterCount() override { return 1; }
	tresult PLUGIN_API getParameterInfo(int32 i, ParameterInfo& info) override
	{
		if (i != 0)
			return kInvalidArgument;
		memset(&info, 0, sizeof(info));
		info.id = kGainId;
		const char16_t* t = u"Gain";
		for (int k = 0; t[k]; k++)
			info.title[k] = t[k];
		info.defaultNormalizedValue = 0.5;
		info.flags = ParameterInfo::kCanAutomate;
		return kResultOk;
	}
	tresult PLUGIN_API getParamStringByValue(ParamID, ParamValue, String128) override { return kNotImplemented; }
	tresult PLUGIN_API getParamValueByString(ParamID, TChar*, ParamValue&) override { return kNotImplemented; }
	ParamValue PLUGIN_API normalizedParamToPlain(ParamID, ParamValue v) override { return v * 2; }
	ParamValue PLUGIN_API plainParamToNormalized(ParamID, ParamValue v) override { return v / 2; }
	ParamValue PLUGIN_API getParamNormalized(ParamID) override { return norm; }
	tresult PLUGIN_API setParamNormalized(ParamID, ParamValue v) override
	{
		norm = v;
		return kResultOk;
	}
	tresult PLUGIN_API setComponentHandler(IComponentHandler*) override { return kResultOk; }
	IPlugView* PLUGIN_API createView(FIDString) override { return nullptr; }
};

class Factory : public IPluginFactory
{
public:
	tresult PLUGIN_API queryInterface(const TUID _iid, void** obj) override
	{
		if (FUnknownPrivate::iidEqual(_iid, IPluginFactory::iid) || FUnknownPrivate::iidEqual(_iid, FUnknown::iid))
		{
			*obj = this;
			return kResultOk;
		}
		*obj = nullptr;
		return kNoInterface;
	}
	uint32 PLUGIN_API addRef() override { return 1; }
	uint32 PLUGIN_API release() override { return 1; }
	tresult PLUGIN_API getFactoryInfo(PFactoryInfo* info) override
	{
		memset(info, 0, sizeof(*info));
		strcpy_s(info->vendor, "DDALKKAK EQ tests");
		return kResultOk;
	}
	int32 PLUGIN_API countClasses() override { return 2; }
	tresult PLUGIN_API getClassInfo(int32 i, PClassInfo* info) override
	{
		memset(info, 0, sizeof(*info));
		info->cardinality = PClassInfo::kManyInstances;
		if (i == 0)
		{
			memcpy(info->cid, kCompCid, sizeof(TUID));
			strcpy_s(info->category, kVstAudioEffectClass);
			strcpy_s(info->name, "DDK Test Gain");
			return kResultOk;
		}
		if (i == 1)
		{
			memcpy(info->cid, kCtrlCid, sizeof(TUID));
			strcpy_s(info->category, kVstComponentControllerClass);
			strcpy_s(info->name, "DDK Test Gain Controller");
			return kResultOk;
		}
		return kInvalidArgument;
	}
	tresult PLUGIN_API createInstance(FIDString cid, FIDString _iid, void** obj) override
	{
		if (FUnknownPrivate::iidEqual(cid, kCompCid))
		{
			Comp* c = new Comp();
			tresult r = c->queryInterface(_iid, obj);
			c->release();
			return r;
		}
		if (FUnknownPrivate::iidEqual(cid, kCtrlCid))
		{
			Ctrl* c = new Ctrl();
			tresult r = c->queryInterface(_iid, obj);
			c->release();
			return r;
		}
		*obj = nullptr;
		return kNoInterface;
	}
};

static Factory g_factory;

extern "C" __declspec(dllexport) IPluginFactory* PLUGIN_API GetPluginFactory()
{
	return &g_factory;
}
