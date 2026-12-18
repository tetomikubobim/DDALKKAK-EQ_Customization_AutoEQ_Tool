// 플러그인 코드를 부를 때 씌우는 보호막 (VST2 · VST3 공통). 오디오 서비스(audiodg) 안에서 남의 코드가 돌기 때문에:
// 1. 스택 넘침: 스레드마다 처리기가 쓸 스택 여유를 잡아 두고, 넘쳤으면 지킴 페이지를 다시 세움 (안 하면 두 번째 넘침에서 프로세스가 죽음)
// 2. CPU 계산 설정(MXCSR: 반올림 · 아주 작은 수 처리): 플러그인이 바꿔 놓고 안 돌려놔도 부르기 전 값으로 되돌림
// 3. 터지면 기록: <상태 폴더>\crash\crash.log 에 한 줄 + 덤프 파일 (프로세스마다 몇 개까지만)
// __try 가 있는 함수에는 풀어야 할 C++ 객체가 없어야 함 → 여기 템플릿에는 없음, 부르는 쪽 람다 안의 것은 상관없음.
#pragma once

#include <windows.h>

#include <xmmintrin.h>

namespace ddk
{
struct GuardResult
{
	unsigned long code = 0;   // 0 = 정상, 아니면 예외 코드 (EXCEPTION_STACK_OVERFLOW 등)
	explicit operator bool() const { return code == 0; }
};

void GuardPrepareThread();                                                  // 1. 스택 여유 (스레드마다 한 번)
int GuardFilter(EXCEPTION_POINTERS* ep, const wchar_t* who, unsigned long& code);   // 3. 기록 · 덤프
void GuardAfter(unsigned long code);                                        // 1. 스택 넘침이면 지킴 페이지 다시

// f() 를 부르고 결과를 돌려줌. who = 플러그인 이름 (기록용, 없으면 nullptr)
template <class F>
GuardResult GuardedCall(F&& f, const wchar_t* who)
{
	GuardPrepareThread();
	const unsigned int csr = _mm_getcsr();
	GuardResult r;
	__try
	{
		f();
	}
	__except (GuardFilter(GetExceptionInformation(), who, r.code))
	{
	}
	_mm_setcsr(csr);   // 2. 정상으로 끝나도 되돌림
	GuardAfter(r.code);
	return r;
}

// 시험용: 기록 폴더 (비우면 상태 폴더\crash). 덤프 수 세기를 처음으로.
void GuardSetFolder(const wchar_t* folder);
}  // namespace ddk
