#include "PluginGuard.h"

#include "../apo/Shared.h"

#include <dbghelp.h>   // 형식만 씀 (dbghelp.dll 은 터질 때만 불러옴)
#include <malloc.h>

#include <cstdio>
#include <cwchar>
#include <string>

namespace ddk
{
namespace
{
constexpr ULONG kStackSpare = 64 * 1024;   // 스택이 넘쳤을 때 처리기 · 기록이 쓸 여유
constexpr LONG kMaxDumps = 3;              // 프로세스마다 덤프는 이만큼만 (같은 플러그인이 계속 터져도 디스크가 안 참)
constexpr int kKeepDumps = 8;              // 폴더에 남기는 덤프 수 (오래된 것부터 지움)
constexpr long long kMaxLog = 64 * 1024;   // crash.log 가 이보다 크면 .old 로 돌림

thread_local bool t_prepared = false;
volatile LONG g_dumps = 0;
SRWLOCK g_lock = SRWLOCK_INIT;
std::wstring g_folder;   // 비면 상태 폴더\crash
bool g_folderSet = false;

std::wstring Folder()
{
	AcquireSRWLockExclusive(&g_lock);
	if (!g_folderSet)
	{
		g_folder = StatusDir() + L"\\crash";
		g_folderSet = true;
	}
	std::wstring f = g_folder;
	ReleaseSRWLockExclusive(&g_lock);
	return f;
}

// 덤프는 따로 스레드에서 씀 (스택이 넘친 스레드에서는 dbghelp 를 부를 스택이 없음)
struct DumpJob
{
	EXCEPTION_POINTERS* ep;
	DWORD thread;
	const wchar_t* path;
	bool ok;
};

using MiniDumpFn = decltype(&MiniDumpWriteDump);

DWORD WINAPI DumpThread(void* p)
{
	auto* job = static_cast<DumpJob*>(p);
	HMODULE dbg = LoadLibraryW(L"dbghelp.dll");
	auto write = dbg ? reinterpret_cast<MiniDumpFn>(GetProcAddress(dbg, "MiniDumpWriteDump")) : nullptr;
	if (write)
	{
		HANDLE f = CreateFileW(job->path, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
		if (f != INVALID_HANDLE_VALUE)
		{
			MINIDUMP_EXCEPTION_INFORMATION info = {job->thread, job->ep, FALSE};
			// MiniDumpNormal: 스레드 · 스택 · 모듈 목록만 (작고, 소리나 설정 내용은 안 들어감)
			job->ok = write(GetCurrentProcess(), GetCurrentProcessId(), f, MiniDumpNormal, &info, nullptr, nullptr) != FALSE;
			CloseHandle(f);
			if (!job->ok)
				DeleteFileW(job->path);
		}
	}
	if (dbg)
		FreeLibrary(dbg);
	return 0;
}

void PruneDumps(const std::wstring& dir)
{
	for (;;)
	{
		WIN32_FIND_DATAW fd;
		HANDLE h = FindFirstFileW((dir + L"\\*.dmp").c_str(), &fd);
		if (h == INVALID_HANDLE_VALUE)
			return;
		int n = 0;
		FILETIME oldest = {MAXDWORD, MAXDWORD};
		std::wstring victim;
		do
		{
			n++;
			if (CompareFileTime(&fd.ftLastWriteTime, &oldest) < 0)
			{
				oldest = fd.ftLastWriteTime;
				victim = fd.cFileName;
			}
		} while (FindNextFileW(h, &fd));
		FindClose(h);
		if (n < kKeepDumps || victim.empty() || !DeleteFileW((dir + L"\\" + victim).c_str()))
			return;
	}
}

std::wstring ModuleOf(const void* addr)
{
	HMODULE m = nullptr;
	wchar_t buf[MAX_PATH] = {};
	if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
			static_cast<LPCWSTR>(addr), &m) &&
		GetModuleFileNameW(m, buf, MAX_PATH))
	{
		const wchar_t* slash = wcsrchr(buf, L'\\');
		return slash ? slash + 1 : buf;
	}
	return L"?";
}

void AppendLog(const std::wstring& dir, const std::wstring& line)
{
	const std::wstring log = dir + L"\\crash.log";
	WIN32_FILE_ATTRIBUTE_DATA a;
	if (GetFileAttributesExW(log.c_str(), GetFileExInfoStandard, &a) &&
		((static_cast<long long>(a.nFileSizeHigh) << 32) | a.nFileSizeLow) > kMaxLog)
		MoveFileExW(log.c_str(), (log + L".old").c_str(), MOVEFILE_REPLACE_EXISTING);
	HANDLE f = CreateFileW(log.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS,
		FILE_ATTRIBUTE_NORMAL, nullptr);
	if (f == INVALID_HANDLE_VALUE)
		return;
	int n = WideCharToMultiByte(CP_UTF8, 0, line.c_str(), static_cast<int>(line.size()), nullptr, 0, nullptr, nullptr);
	std::string u(static_cast<size_t>(n > 0 ? n : 0), '\0');
	if (n > 0)
		WideCharToMultiByte(CP_UTF8, 0, line.c_str(), static_cast<int>(line.size()), u.data(), n, nullptr, nullptr);
	u += "\r\n";
	DWORD w = 0;
	WriteFile(f, u.data(), static_cast<DWORD>(u.size()), &w, nullptr);
	CloseHandle(f);
}
}  // namespace

void GuardPrepareThread()
{
	if (t_prepared)
		return;
	t_prepared = true;
	ULONG spare = kStackSpare;
	SetThreadStackGuarantee(&spare);   // 이미 더 크면 그대로
}

int GuardFilter(EXCEPTION_POINTERS* ep, const wchar_t* who, unsigned long& code)
{
	code = ep && ep->ExceptionRecord ? ep->ExceptionRecord->ExceptionCode : 1;
	if (code == 0)
		code = 1;
	const std::wstring dir = Folder();
	CreateDirectoryW(dir.c_str(), nullptr);
	SYSTEMTIME st;
	GetLocalTime(&st);
	wchar_t stamp[64];
	swprintf(stamp, 64, L"%04u-%02u-%02u %02u:%02u:%02u", st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond);
	wchar_t hex[16];
	swprintf(hex, 16, L"0x%08lX", code);
	wchar_t exe[MAX_PATH] = {};
	GetModuleFileNameW(nullptr, exe, MAX_PATH);
	const wchar_t* exeName = wcsrchr(exe, L'\\') ? wcsrchr(exe, L'\\') + 1 : exe;
	std::wstring dump = L"-";
	const LONG nth = InterlockedIncrement(&g_dumps);
	if (nth <= kMaxDumps)
	{
		PruneDumps(dir);
		wchar_t name[96];
		swprintf(name, 96, L"ddk_%04u%02u%02u_%02u%02u%02u_%lu_%ld.dmp", st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute,
			st.wSecond, GetCurrentProcessId(), nth);
		const std::wstring path = dir + L"\\" + name;
		DumpJob job = {ep, GetCurrentThreadId(), path.c_str(), false};
		if (HANDLE t = CreateThread(nullptr, 256 * 1024, DumpThread, &job, 0, nullptr))
		{
			WaitForSingleObject(t, 10000);
			CloseHandle(t);
		}
		if (job.ok)
			dump = name;
	}
	// 시각 · 플러그인 · 예외 코드 · 터진 모듈 · 덤프 · 프로세스
	AppendLog(dir, std::wstring(stamp) + L"\t" + (who && *who ? who : L"?") + L"\t" + hex + L"\t" +
		ModuleOf(ep && ep->ExceptionRecord ? ep->ExceptionRecord->ExceptionAddress : nullptr) + L"\t" + dump + L"\t" + exeName);
	return EXCEPTION_EXECUTE_HANDLER;
}

void GuardAfter(unsigned long code)
{
	if (code == EXCEPTION_STACK_OVERFLOW)
		_resetstkoflw();   // 지킴 페이지를 다시 세움 (다음 넘침도 잡히게)
}

void GuardSetFolder(const wchar_t* folder)
{
	AcquireSRWLockExclusive(&g_lock);
	g_folder = folder && *folder ? folder : StatusDir() + L"\\crash";
	g_folderSet = true;
	ReleaseSRWLockExclusive(&g_lock);
	InterlockedExchange(&g_dumps, 0);
}
}  // namespace ddk
