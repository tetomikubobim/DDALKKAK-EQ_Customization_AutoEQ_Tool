// 엔진 테스트용 작은 VST2 플러그인 (DdkTestGain2.dll). 입출력 2/2 고정.
// 출력 = 입력 × 게인. 파라미터 0 "Gain" (값 × 2). 칭크 = [float 게인][int32 모드], 모드는 아래 Misbehave (1 접근 위반 · 2 스택 넘침 · 3 MXCSR).
#include "../vst/Vst2Abi.h"

#include <xmmintrin.h>

#include <cstring>

using namespace ddk::v2;

// 시험용 고장 (mode): 1 = 접근 위반, 2 = 스택 넘침, 3 = CPU 계산 설정(MXCSR)을 바꿔 놓고 안 돌려놓음, 4 = 준비(setActive)에서 터짐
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

namespace
{
struct Plug
{
	Effect fx;
	float gain = 1.0f;
	int32_t mode = 0;
	unsigned char chunk[8];
};

Plug* Me(Effect* e) { return reinterpret_cast<Plug*>(e->object); }

intptr_t __cdecl Dispatch(Effect* e, int32_t op, int32_t index, intptr_t value, void* ptr, float)
{
	Plug* p = Me(e);
	switch (op)
	{
	case OpClose:
		delete p;
		return 1;
	case OpGetParamName:
		if (index == 0)
			strcpy_s(static_cast<char*>(ptr), 8, "Gain");
		return 1;
	case OpGetEffectName:
		strcpy_s(static_cast<char*>(ptr), 32, "DDK Test Gain 2");
		return 1;
	case OpGetChunk:
		memcpy(p->chunk, &p->gain, 4);
		memcpy(p->chunk + 4, &p->mode, 4);
		*static_cast<void**>(ptr) = p->chunk;
		return 8;
	case OpSetChunk:
		if (value >= 4)
			memcpy(&p->gain, ptr, 4);
		if (value >= 8)
			memcpy(&p->mode, static_cast<char*>(ptr) + 4, 4);
		return 1;
	case OpGetVstVersion:
		return 2400;
	default:
		return 0;
	}
}

void __cdecl SetParam(Effect* e, int32_t index, float v)
{
	if (index == 0)
		Me(e)->gain = v * 2.0f;
}

float __cdecl GetParam(Effect* e, int32_t index) { return index == 0 ? Me(e)->gain / 2.0f : 0.0f; }

void __cdecl Replacing(Effect* e, float** in, float** out, int32_t n)
{
	Plug* p = Me(e);
	Misbehave(p->mode);
	for (int c = 0; c < 2; c++)
		for (int32_t i = 0; i < n; i++)
			out[c][i] = in[c][i] * p->gain;
}
}  // namespace

extern "C" __declspec(dllexport) Effect* VSTPluginMain(HostCallback host)
{
	if (!host || host(nullptr, HostVersion, 0, 0, nullptr, 0) < 2400)
		return nullptr;
	Plug* p = new Plug();
	memset(&p->fx, 0, sizeof(p->fx));
	p->fx.magic = kMagic;
	p->fx.dispatcher = &Dispatch;
	p->fx.setParameter = &SetParam;
	p->fx.getParameter = &GetParam;
	p->fx.numPrograms = 1;
	p->fx.numParams = 1;
	p->fx.numInputs = 2;
	p->fx.numOutputs = 2;
	p->fx.flags = kFlagCanReplacing | kFlagProgramChunks;
	p->fx.initialDelay = 5;
	p->fx.object = p;
	p->fx.uniqueId = 0x44444B32;
	p->fx.version = 1;
	p->fx.processReplacing = &Replacing;
	return &p->fx;
}
