// 설정 파일 검사 · 응답 측정 (엔진과 같은 코드). 앱의 미리 보기·테스트용.
//   DdkCheck <config.txt> [--rate 48000] [--channels 2] [--mask 0x3] [--device "이름"] [--connection "이름"]
//            [--guid {…}] [--stage post-mix] [--response f1,f2,…] [--ir out.bin] [--ir-len 65536] [--volume dB]
// 출력 (UTF-8, 탭 구분):
//   channels\tL\tR…
//   error|warning|info\t파일:줄\t메시지
//   note\t…                  (아직 처리 안 하는 명령)
//   response\t입력\t출력\tHz\tdB   (--response: 입력 채널 하나에 임펄스를 넣었을 때 각 출력 채널의 크기)
//   ok\terrors=N
#include "../core/Config.h"
#include "../core/Engine.h"
#include "../core/Text.h"

#include <windows.h>

#include <cmath>
#include <complex>
#include <algorithm>
#include <cstdio>
#include <limits>
#include <string>
#include <vector>

using namespace ddk;

static void Out(const std::wstring& s)
{
	std::string u = ToUtf8(s + L"\n");
	fwrite(u.data(), 1, u.size(), stdout);
}

// 입력 하나에 임펄스를 넣고 나온 것 (n × 채널)
static std::vector<float> Impulse(Engine& e, int input, int n, int ch, int block)
{
	e.Reset();
	std::vector<float> buf(static_cast<size_t>(n) * ch, 0.0f);
	buf[input] = 1.0f;
	for (int off = 0; off < n; off += block)
	{
		float* at = buf.data() + static_cast<size_t>(off) * ch;
		e.Process(at, ch, at, ch, (std::min)(block, n - off));
	}
	return buf;
}

static double Energy(const std::vector<float>& x)
{
	double s = 0;
	for (float v : x)
		s += static_cast<double>(v) * v;
	return s;
}

// 플러그인은 필터 파일을 뒤에서 늦게 불러오기도 함 (그동안 무음이거나 원음) → 두 번 잰 것이 같아질 때까지 다시 잼.
// 계속 무음인 입력이 있으면 아직 불러오는 중일 수 있어 3초까지, 늘 조금씩 달라지는 플러그인은 2초까지만.
static void WaitSteady(Engine& e, std::vector<std::vector<float>>& irs, int n, int ch, int block)
{
	const ULONGLONG t0 = GetTickCount64();
	while (true)
	{
		Sleep(200);
		bool steady = true, silent = false;
		for (size_t c = 0; c < irs.size(); c++)
		{
			std::vector<float> now = Impulse(e, static_cast<int>(c), n, ch, block);
			double diff = 0;
			for (size_t i = 0; i < now.size(); i++)
				diff += (static_cast<double>(now[i]) - irs[c][i]) * (static_cast<double>(now[i]) - irs[c][i]);
			const double en = Energy(now);
			silent = silent || en < 1e-14;
			steady = steady && diff <= 1e-4 * en + 1e-16;
			irs[c] = std::move(now);
		}
		const ULONGLONG ms = GetTickCount64() - t0;
		if ((steady && !silent && ms >= 400) || ms >= (silent ? 3000u : 2000u))
			return;
	}
}

int wmain(int argc, wchar_t** argv)
{
	if (argc < 2)
	{
		Out(L"usage: DdkCheck <config> [--rate R] [--channels N] [--mask M] [--device D] [--connection C] [--guid G] "
			L"[--stage S] [--response f1,f2,...] [--ir out.bin] [--ir-len N]");
		return 2;
	}
	Context ctx;
	std::vector<double> freqs;
	float volume = std::numeric_limits<float>::quiet_NaN();
	double benchSeconds = 0;
	int block = 480;
	bool paced = false;   // --paced 1: 실제 재생처럼 블록 주기마다 잠들었다 깨서 처리 (깨어난 코어가 느린 것까지 잼)
	int irBlock = 4096;   // --ir 에서 한 번에 넣는 프레임 (실제 장치처럼 작게 주면 실시간 조건을 흉내냄)
	std::wstring irPath;
	int irLen = 1 << 16;
	for (int i = 2; i + 1 < argc; i += 2)
	{
		std::wstring k = argv[i], v = argv[i + 1];
		if (k == L"--rate")
			ctx.sampleRate = _wtof(v.c_str());
		else if (k == L"--channels")
			ctx.inputChannels = ctx.outputChannels = _wtoi(v.c_str());
		else if (k == L"--mask")
			ctx.channelMask = static_cast<unsigned>(wcstoul(v.c_str(), nullptr, 0));
		else if (k == L"--device")
			ctx.deviceName = v;
		else if (k == L"--connection")
			ctx.connectionName = v;
		else if (k == L"--guid")
			ctx.deviceGuid = v;
		else if (k == L"--bench")
			benchSeconds = _wtof(v.c_str());
		else if (k == L"--paced")
			paced = _wtoi(v.c_str()) != 0;
		else if (k == L"--block")
			block = (std::max)(16, _wtoi(v.c_str()));
		else if (k == L"--ir")
			irPath = v;
		else if (k == L"--ir-block")
			irBlock = (std::max)(16, (std::min)(1 << 16, _wtoi(v.c_str())));
		else if (k == L"--ir-len")
			irLen = (std::min)(1 << 20, (std::max)(1024, _wtoi(v.c_str())));
		else if (k == L"--volume")   // 라우드니스 보정이 볼 볼륨 (dB)
			volume = static_cast<float>(_wtof(v.c_str()));
		else if (k == L"--stage")
			ctx.stage = v;
		else if (k == L"--response")
			for (auto& f : Split(v, L','))
			{
				double x;
				if (ParseNumber(Trim(f), x))
					freqs.push_back(x);
			}
	}
	Program p = LoadConfig(argv[1], ctx);
	std::wstring names = L"channels";
	for (auto& n : p.channelNames)
		names += L"\t" + n;
	Out(names);
	Engine eng;
	eng.Build(p, ctx.sampleRate, 4096);
	eng.SetVolume(volume);
	eng.SetMeasuring(true);
	std::vector<Diagnostic> all = p.diagnostics;
	all.insert(all.end(), eng.Diagnostics().begin(), eng.Diagnostics().end());
	int errors = 0;
	for (auto& d : all)
	{
		const wchar_t* lv = d.level == Diagnostic::Level::Error ? L"error" : d.level == Diagnostic::Level::Warning ? L"warning" : L"info";
		errors += d.level == Diagnostic::Level::Error;
		Out(std::wstring(lv) + L"\t" + d.file + L":" + std::to_wstring(d.line) + L"\t" + d.message);
	}
	for (auto& note : eng.Notes())
		Out(L"note\t" + note);
	Out(L"tail\t" + std::to_wstring(eng.TailFrames()));
	if (!freqs.empty())
	{
		const int n = 1 << 17;
		int ch = ctx.outputChannels;
		for (int c = 0; c < ch; c++)
		{
			eng.Reset();
			std::vector<float> buf(static_cast<size_t>(n) * ch, 0.0f);
			buf[c] = 1.0f;
			for (int off = 0; off < n; off += 4096)
				eng.Process(buf.data() + static_cast<size_t>(off) * ch, ch, buf.data() + static_cast<size_t>(off) * ch, ch, 4096);
			for (int o = 0; o < ch; o++)
				for (double f : freqs)
				{
					std::complex<double> acc = 0;
					double w = -2.0 * 3.14159265358979323846 * f / ctx.sampleRate;
					for (int t = 0; t < n; t++)
					{
						float x = buf[static_cast<size_t>(t) * ch + o];
						if (x != 0.0f)
							acc += static_cast<double>(x) * std::polar(1.0, w * t);
					}
					double mag = std::abs(acc);
					wchar_t line[128];
					swprintf_s(line, L"response\t%d\t%d\t%.6g\t%.4f", c, o, f, mag > 1e-12 ? 20 * std::log10(mag) : -240.0);
					Out(line);
				}
		}
	}
	if (!irPath.empty())
	{
		// 임펄스 응답 (앱의 EQ 그래프용): 머리 "DDKIR1" + int32 n, 채널, 입력 수, 샘플레이트
		// + 입력마다 n×채널 float (인터리브). 입력은 앞의 두 채널 (L · R) 만.
		const int ch = ctx.outputChannels, ins = (std::min)(ch, 2), n = irLen;
		FILE* f = _wfopen(irPath.c_str(), L"wb");
		if (!f)
			Out(L"error\t\tcannot write " + irPath);
		else
		{
			fwrite("DDKIR1", 1, 6, f);
			int head[4] = {n, ch, ins, static_cast<int>(ctx.sampleRate)};
			fwrite(head, sizeof(int), 4, f);
			Engine irEng;                       // 실제 장치처럼: 이 블록 길이로 만들고 그 길이로 넣음
			irEng.Build(p, ctx.sampleRate, irBlock);
			irEng.SetVolume(volume);
			irEng.SetMeasuring(true);
			std::vector<std::vector<float>> irs;
			for (int c = 0; c < ins; c++)
				irs.push_back(Impulse(irEng, c, n, ch, irBlock));
			if (std::any_of(p.ops.begin(), p.ops.end(), [](const Op& o) { return o.kind == Op::Kind::Vst; }))
				WaitSteady(irEng, irs, n, ch, irBlock);
			for (auto& x : irs)
				fwrite(x.data(), sizeof(float), x.size(), f);
			fclose(f);
			Out(L"ir\t" + irPath);
		}
	}
	if (benchSeconds > 0)
	{
		// 실제 장치처럼 block 프레임씩 잡음을 넣고, 처리 시간 / 소리 길이
		Engine be;
		be.Build(p, ctx.sampleRate, block);
		int ch = ctx.outputChannels;
		std::vector<float> io(static_cast<size_t>(block) * ch);
		unsigned seed = 1;
		LARGE_INTEGER fq, t0, t1;
		QueryPerformanceFrequency(&fq);
		int blocks = static_cast<int>(benchSeconds * ctx.sampleRate / block);
		double worst = 0;
		std::vector<double> times;
		times.reserve(static_cast<size_t>(blocks));
		HANDLE tmr = paced ? CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS)
			: nullptr;
		const double period = static_cast<double>(block) / ctx.sampleRate;
		QueryPerformanceCounter(&t0);
		double sleptSum = 0;
		for (int b = 0; b < blocks; b++)
		{
			for (auto& v : io)
				v = ((seed = seed * 1664525u + 1013904223u) >> 9) / 8388608.0f - 1.0f;
			if (paced)
			{
				// 다음 주기까지 잠 (오디오 서비스가 10 ms 마다 부르는 것처럼)
				LARGE_INTEGER now;
				QueryPerformanceCounter(&now);
				double el = static_cast<double>(now.QuadPart - t0.QuadPart) / fq.QuadPart;
				double wait = (b * period) - el;
				if (wait > 0)
				{
					sleptSum += wait;
					LARGE_INTEGER due;
					due.QuadPart = -static_cast<LONGLONG>(wait * 1e7);
					if (tmr && SetWaitableTimer(tmr, &due, 0, nullptr, nullptr, FALSE))
						WaitForSingleObject(tmr, INFINITE);
					else
						Sleep(static_cast<DWORD>(wait * 1000));
				}
			}
			LARGE_INTEGER a, z;
			QueryPerformanceCounter(&a);
			be.Process(io.data(), ch, io.data(), ch, block);
			QueryPerformanceCounter(&z);
			double dt = static_cast<double>(z.QuadPart - a.QuadPart) / fq.QuadPart;
			worst = (std::max)(worst, dt);
			times.push_back(dt);
		}
		std::sort(times.begin(), times.end());
		auto pct = [&](double q) { return times.empty() ? 0.0 : times[static_cast<size_t>(q * (times.size() - 1))]; };
		QueryPerformanceCounter(&t1);
		if (tmr)
			CloseHandle(tmr);
		double used = 0;
		for (double t : times)
			used += t;
		double audio = static_cast<double>(blocks) * block / ctx.sampleRate;
		wchar_t line[260];
		swprintf_s(line, L"bench\tcpu=%.2f%%\tworstBlock=%.3fms\tblockPeriod=%.3fms\tp50=%.3fms\tp99=%.3fms\tp999=%.3fms\tpaced=%d",
			100 * used / audio, worst * 1000, 1000.0 * block / ctx.sampleRate, pct(0.5) * 1000, pct(0.99) * 1000,
			pct(0.999) * 1000, paced ? 1 : 0);
		Out(line);
	}
	Out(L"ok\terrors=" + std::to_wstring(errors));
	return errors ? 1 : 0;
}
