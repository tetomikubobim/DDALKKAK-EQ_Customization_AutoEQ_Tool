// VST3 플러그인 도구 (앱이 부름).
//   DdkVst info <플러그인>                      이름·기본 채널·지연·파라미터
//   DdkVst run <플러그인> [ChunkData] [in] [out]  잡음 2초 처리 (불러오기·처리 점검)
//   DdkVst edit <플러그인> [ChunkData|-] [--io <in> <out>] [--feed <장치 GUID|default>]
//        편집 창. 닫으면 "state\t<base64>" 를 찍음. 여는 동안 설정이 바뀌면 (잠깐 멈춘 뒤) "live\t<base64>".
//        --io: 엔진과 같은 채널 수로 준비 (0 0 = 플러그인 기본)
//        --feed: 그 장치의 출력을 루프백으로 받아 편집용 플러그인에 넣음 → 미터 · 분석 화면이 움직임 (처리한 소리는 버림)
// 출력: UTF-8, 탭 구분
#include "../vst/Plugin.h"

#include <windows.h>
#include <audioclient.h>
#include <mmdeviceapi.h>

#include <algorithm>
#include <atomic>
#include <mutex>
#include <thread>
#include <cmath>
#include <cstdio>
#include <string>
#include <vector>

using namespace ddk;

static void Out(const std::wstring& s)
{
	std::wstring line = s + L"\n";
	int n = WideCharToMultiByte(CP_UTF8, 0, line.c_str(), static_cast<int>(line.size()), nullptr, 0, nullptr, nullptr);
	std::string u(n, '\0');
	WideCharToMultiByte(CP_UTF8, 0, line.c_str(), static_cast<int>(line.size()), u.data(), n, nullptr, nullptr);
	fwrite(u.data(), 1, u.size(), stdout);
	fflush(stdout);
}

// ---------- 루프백 (편집 창에 실제 소리를 넣음) ----------
// 장치 출력을 WASAPI 루프백으로 받아 L · R 만 쌓아 둠. COM 객체는 모두 이 스레드 안에서 만들고 씀.
class LoopbackFeed
{
public:
	~LoopbackFeed() { Stop(); }

	// guid: "{…}" 또는 "default". 성공하면 rate 를 채움 (1.5초 안에 준비 안 되면 실패)
	bool Start(const std::wstring& guid, double& rate)
	{
		guid_ = guid;
		th_ = std::thread([this] { Run(); });
		for (int i = 0; i < 150 && state_ == 0; i++)
			Sleep(10);
		if (state_ != 1)
			return false;
		rate = rate_;
		return true;
	}

	void Stop()
	{
		stop_ = true;
		if (th_.joinable())
			th_.join();
	}

	// 쌓인 프레임 (L,R 인터리브) 을 out 에 옮김 — 최대 maxFrames
	int Pull(std::vector<float>& out, int maxFrames)
	{
		std::lock_guard<std::mutex> g(m_);
		int n = (std::min)(maxFrames, static_cast<int>((buf_.size() - head_) / 2));
		out.assign(buf_.begin() + head_, buf_.begin() + head_ + static_cast<size_t>(n) * 2);
		head_ += static_cast<size_t>(n) * 2;
		if (head_ > 1 << 16 && head_ * 2 > buf_.size())
		{
			buf_.erase(buf_.begin(), buf_.begin() + head_);
			head_ = 0;
		}
		return n;
	}

private:
	void Push(const float* lr, int frames)
	{
		std::lock_guard<std::mutex> g(m_);
		buf_.insert(buf_.end(), lr, lr + static_cast<size_t>(frames) * 2);
		const size_t cap = static_cast<size_t>(rate_) * 2;   // 1초 넘게 밀리면 오래된 것부터 버림
		if (buf_.size() - head_ > cap)
			head_ = buf_.size() - cap;
	}

	void Run()
	{
		CoInitializeEx(nullptr, COINIT_MULTITHREADED);
		IMMDeviceEnumerator* en = nullptr;
		IMMDevice* dev = nullptr;
		IAudioClient* ac = nullptr;
		IAudioCaptureClient* cap = nullptr;
		WAVEFORMATEX* wf = nullptr;
		bool ok = false;
		do
		{
			if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&en))))
				break;
			HRESULT hr = guid_ == L"default" || guid_.empty()
				? en->GetDefaultAudioEndpoint(eRender, eConsole, &dev)
				: en->GetDevice((L"{0.0.0.00000000}." + guid_).c_str(), &dev);
			if (FAILED(hr) || FAILED(dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&ac))))
				break;
			if (FAILED(ac->GetMixFormat(&wf)))
				break;
			if (FAILED(ac->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, 2000000, 0, wf, nullptr)))
				break;
			if (FAILED(ac->GetService(IID_PPV_ARGS(&cap))) || FAILED(ac->Start()))
				break;
			ok = true;
		} while (false);
		bool isFloat = false;
		int ch = 0, bits = 0;
		if (ok)
		{
			ch = wf->nChannels;
			bits = wf->wBitsPerSample;
			isFloat = wf->wFormatTag == WAVE_FORMAT_IEEE_FLOAT ||
				(wf->wFormatTag == WAVE_FORMAT_EXTENSIBLE &&
					reinterpret_cast<WAVEFORMATEXTENSIBLE*>(wf)->SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT);
			ok = ch >= 1 && ((isFloat && bits == 32) || (!isFloat && (bits == 16 || bits == 24 || bits == 32)));
			rate_ = wf->nSamplesPerSec;
		}
		state_ = ok ? 1 : 2;
		std::vector<float> lr;
		while (ok && !stop_)
		{
			UINT32 n = 0;
			while (SUCCEEDED(cap->GetNextPacketSize(&n)) && n > 0)
			{
				BYTE* data = nullptr;
				UINT32 frames = 0;
				DWORD flags = 0;
				if (FAILED(cap->GetBuffer(&data, &frames, &flags, nullptr, nullptr)))
					break;
				lr.assign(static_cast<size_t>(frames) * 2, 0.0f);
				if (!(flags & AUDCLNT_BUFFERFLAGS_SILENT))
					for (UINT32 i = 0; i < frames; i++)
						for (int c = 0; c < 2; c++)
						{
							int sc = c < ch ? c : 0;
							const BYTE* q = data + (static_cast<size_t>(i) * ch + sc) * (bits / 8);
							float v;
							if (isFloat)
								memcpy(&v, q, 4);
							else if (bits == 16)
								v = *reinterpret_cast<const int16_t*>(q) / 32768.0f;
							else if (bits == 24)
								v = static_cast<float>((static_cast<int32_t>(q[0] << 8 | q[1] << 16 | q[2] << 24)) >> 8) / 8388608.0f;
							else
								v = *reinterpret_cast<const int32_t*>(q) / 2147483648.0f;
							lr[static_cast<size_t>(i) * 2 + c] = v;
						}
				cap->ReleaseBuffer(frames);
				Push(lr.data(), static_cast<int>(frames));
			}
			Sleep(5);
		}
		if (ac)
			ac->Stop();
		if (wf)
			CoTaskMemFree(wf);
		if (cap)
			cap->Release();
		if (ac)
			ac->Release();
		if (dev)
			dev->Release();
		if (en)
			en->Release();
		CoUninitialize();
	}

	std::wstring guid_;
	std::thread th_;
	std::atomic<bool> stop_{false};
	std::atomic<int> state_{0};   // 0 준비 중 · 1 됨 · 2 실패
	double rate_ = 48000;
	std::mutex m_;
	std::vector<float> buf_;
	size_t head_ = 0;
};

// ---------- 편집 창 ----------
static const int kBlock = 480;
static Plugin* g_plug = nullptr;
static LoopbackFeed* g_feed = nullptr;
static std::vector<std::vector<float>> g_in, g_out;
static std::vector<float*> g_inP, g_outP;
static std::vector<float> g_lr;
static ULONGLONG g_lastAudio = 0;
static long long g_fedFrames = 0;   // 루프백에서 받아 넣은 프레임 (닫을 때 "feed" 로 알려 줌)
static float g_fedPeak = 0.0f;
// 바로 적용: 상태가 바뀌고 잠깐 그대로면 "live" 로 내보냄
static std::vector<uint8_t> g_sent, g_seen;
static ULONGLONG g_seenAt = 0, g_lastCheck = 0;

static void FitWindow(HWND w, int cw, int ch)
{
	RECT r = {0, 0, cw, ch};
	DWORD style = static_cast<DWORD>(GetWindowLongPtrW(w, GWL_STYLE));
	AdjustWindowRectEx(&r, style, FALSE, 0);
	SetWindowPos(w, nullptr, 0, 0, r.right - r.left, r.bottom - r.top, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
}

static void ProcessBlock(int frames)
{
	g_plug->Process(g_inP.data(), g_outP.data(), frames);
}

static void Tick()
{
	g_plug->EditorIdle();
	const ULONGLONG now = GetTickCount64();
	bool fed = false;
	if (g_feed)
	{
		int n;
		while ((n = g_feed->Pull(g_lr, kBlock)) > 0)
		{
			for (size_t c = 0; c < g_in.size(); c++)
				for (int i = 0; i < n; i++)
					g_in[c][i] = c < 2 ? g_lr[static_cast<size_t>(i) * 2 + c]
						: 0.0f;
			if (g_in.size() == 1)
				for (int i = 0; i < n; i++)
					g_in[0][i] = 0.5f * (g_lr[static_cast<size_t>(i) * 2] + g_lr[static_cast<size_t>(i) * 2 + 1]);
			for (int i = 0; i < n * 2; i++)
				g_fedPeak = (std::max)(g_fedPeak, std::fabs(g_lr[static_cast<size_t>(i)]));
			ProcessBlock(n);
			g_fedFrames += n;
			fed = true;
			g_lastAudio = now;
		}
	}
	// 소리가 안 들어오면: 편집한 값이 처리부에 닿도록 조용한 블록을 돌림 (소리가 오는 중엔 끼우지 않음)
	if (!fed && now - g_lastAudio > 150)
	{
		for (auto& b : g_in)
			std::fill(b.begin(), b.end(), 0.0f);
		ProcessBlock(kBlock);
	}
	if (now - g_lastCheck >= 250)
	{
		g_lastCheck = now;
		std::vector<uint8_t> st;
		if (g_plug->GetState(st))
		{
			if (st != g_seen)
			{
				g_seen = st;
				g_seenAt = now;
			}
			else if (st != g_sent && now - g_seenAt >= 400)
			{
				g_sent = st;
				Out(L"live\t" + Base64Encode(st));
			}
		}
	}
}

static LRESULT CALLBACK EditProc(HWND w, UINT msg, WPARAM wp, LPARAM lp)
{
	switch (msg)
	{
	case WM_TIMER:
		if (g_plug)
			Tick();
		return 0;
	case WM_CLOSE:
		DestroyWindow(w);
		return 0;
	case WM_DESTROY:
		PostQuitMessage(0);
		return 0;
	}
	return DefWindowProcW(w, msg, wp, lp);
}

static int Edit(Plugin& p, int inCh, int outCh, const std::wstring& feedGuid)
{
	std::wstring err;
	double rate = 48000;
	LoopbackFeed feed;
	if (!feedGuid.empty())
	{
		if (feed.Start(feedGuid, rate))
			g_feed = &feed;
		else
			Out(L"note\tno live audio for the meters (could not open the device output)");
	}
	if (!p.Prepare(rate, kBlock, inCh, outCh, err))
	{
		std::wstring err2;
		if ((inCh == 0 && outCh == 0) || !p.Prepare(rate, kBlock, 0, 0, err2))
		{
			Out(L"error\t" + err);
			return 1;
		}
	}
	if (!p.HasEditor())
	{
		Out(L"error\tthis plug-in has no editor window");
		return 1;
	}
	g_in.assign(p.InChannels(), std::vector<float>(kBlock));
	g_out.assign(p.OutChannels(), std::vector<float>(kBlock));
	for (auto& b : g_in)
		g_inP.push_back(b.data());
	for (auto& b : g_out)
		g_outP.push_back(b.data());
	g_plug = &p;
	p.GetState(g_sent);
	g_seen = g_sent;
	WNDCLASSW wc = {};
	wc.lpfnWndProc = EditProc;
	wc.hInstance = GetModuleHandleW(nullptr);
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	wc.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
	wc.hIcon = LoadIconW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(1));
	wc.lpszClassName = L"DdkVstEditor";
	RegisterClassW(&wc);
	std::wstring title = p.Name() + L" - DDALKKAK EQ";
	HWND w = CreateWindowExW(0, wc.lpszClassName, title.c_str(), WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX,
		CW_USEDEFAULT, CW_USEDEFAULT, 640, 400, nullptr, nullptr, wc.hInstance, nullptr);
	p.onResize = [w](int cw, int ch) { FitWindow(w, cw, ch); };
	int cw = 640, ch = 400;
	if (!p.OpenEditor(w, cw, ch))
	{
		DestroyWindow(w);
		Out(L"error\tthe plug-in editor did not open");
		return 1;
	}
	FitWindow(w, cw, ch);
	ShowWindow(w, SW_SHOWNORMAL);
	SetForegroundWindow(w);
	SetTimer(w, 1, 10, nullptr);
	Out(L"ready");
	MSG m;
	while (GetMessageW(&m, nullptr, 0, 0) > 0)
	{
		TranslateMessage(&m);
		DispatchMessageW(&m);
	}
	p.CloseEditor();
	if (g_feed)
	{
		wchar_t line[96];
		swprintf_s(line, L"feed\t%lld\t%.1f dBFS", g_fedFrames, 20 * std::log10(g_fedPeak + 1e-9f));
		Out(line);
	}
	g_feed = nullptr;
	feed.Stop();
	std::vector<uint8_t> st;
	if (p.GetState(st))
		Out(L"state\t" + Base64Encode(st));
	else
		Out(L"error\tthe plug-in did not return its state");
	g_plug = nullptr;
	return 0;
}

// ChunkData 인자: base64 그대로, 또는 @파일 (명령줄 길이 제한 때문에)
static bool ReadChunkArg(const std::wstring& a, std::vector<uint8_t>& out)
{
	if (a.empty() || a[0] != L'@')
		return Base64Decode(a, out);
	FILE* f = nullptr;
	if (_wfopen_s(&f, a.c_str() + 1, L"rb") != 0 || !f)
		return false;
	std::string t;
	char buf[4096];
	size_t n;
	while ((n = fread(buf, 1, sizeof(buf), f)) > 0)
		t.append(buf, n);
	fclose(f);
	return Base64Decode(std::wstring(t.begin(), t.end()), out);
}

int wmain(int argc, wchar_t** argv)
{
	if (argc < 3)
	{
		Out(L"usage: DdkVst info <plugin> | run <plugin> [chunkBase64|-] [in] [out]");
		return 2;
	}
	CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
	OleInitialize(nullptr);   // 드래그 앤 드롭 등을 쓰는 편집 창
	if (std::wstring(argv[1]) == L"edit" && std::wstring(argv[2]).find(L".vst3") != std::wstring::npos)
		SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);   // VST3 는 스스로 배율을 맞춤
	std::wstring cmd = argv[1], path = argv[2];
	std::wstring err;
	std::unique_ptr<Plugin> pp = OpenPlugin(path, err);
	if (!pp)
	{
		Out(L"error\t" + err);
		return 1;
	}
	Plugin& p = *pp;
	Out(L"name\t" + p.Name());
	Out(std::wstring(L"kind\t") + p.Kind());
	if (cmd == L"info")
	{
		for (auto& pn : p.ParamNames())
			Out(L"param\t" + pn);
		if (!p.Prepare(48000, 512, 0, 0, err))
			Out(L"error\t" + err);
		Out(L"channels\t" + std::to_wstring(p.InChannels()) + L"\t" + std::to_wstring(p.OutChannels()));
		Out(L"latency\t" + std::to_wstring(p.Latency()));
		std::vector<uint8_t> st;
		if (p.GetState(st))
			Out(L"state\t" + Base64Encode(st));
		return 0;
	}
	if (cmd == L"edit")
	{
		if (argc >= 4 && std::wstring(argv[3]) != L"-" && std::wstring(argv[3]).rfind(L"--", 0) != 0)
		{
			std::vector<uint8_t> chunk;
			if (!ReadChunkArg(argv[3], chunk) || !p.SetState(chunk, err))
				Out(L"error\tstate: " + err);
		}
		int inCh = 0, outCh = 0;
		std::wstring feed;
		for (int i = 3; i < argc; i++)
		{
			std::wstring a = argv[i];
			if (a == L"--io" && i + 2 < argc)
				inCh = _wtoi(argv[i + 1]), outCh = _wtoi(argv[i + 2]), i += 2;
			else if (a == L"--feed" && i + 1 < argc)
				feed = argv[++i];
		}
		return Edit(p, inCh, outCh, feed);
	}
	if (cmd == L"run")
	{
		if (argc >= 4 && std::wstring(argv[3]) != L"-")
		{
			std::vector<uint8_t> chunk;
			if (!ReadChunkArg(argv[3], chunk) || !p.SetState(chunk, err))
				Out(L"error\tstate: " + err);
			else
				Out(L"state\tapplied " + std::to_wstring(chunk.size()) + L" bytes");
		}
		int in = argc >= 5 ? _wtoi(argv[4]) : 2, out = argc >= 6 ? _wtoi(argv[5]) : 2;
		const int block = 480;
		if (!p.Prepare(48000, block, in, out, err))
		{
			Out(L"error\t" + err);
			return 1;
		}
		Out(L"channels\t" + std::to_wstring(p.InChannels()) + L"\t" + std::to_wstring(p.OutChannels()));
		Out(L"latency\t" + std::to_wstring(p.Latency()));
		std::vector<std::vector<float>> ib(p.InChannels(), std::vector<float>(block)), ob(p.OutChannels(), std::vector<float>(block));
		std::vector<float*> ip, op;
		for (auto& b : ib)
			ip.push_back(b.data());
		for (auto& b : ob)
			op.push_back(b.data());
		unsigned seed = 7;
		std::vector<double> eIn(ib.size(), 0), eOut(ob.size(), 0);
		LARGE_INTEGER fq, t0, t1;
		QueryPerformanceFrequency(&fq);
		QueryPerformanceCounter(&t0);
		const int blocks = 200;   // 2초
		for (int b = 0; b < blocks; b++)
		{
			for (size_t c = 0; c < ib.size(); c++)
				for (int i = 0; i < block; i++)
				{
					seed = seed * 1664525u + 1013904223u;
					float v = ((seed >> 9) / 8388608.0f - 1.0f) * 0.1f;
					ib[c][i] = v;
					eIn[c] += v * v;
				}
			p.Process(ip.data(), op.data(), block);
			for (size_t c = 0; c < ob.size(); c++)
				for (int i = 0; i < block; i++)
					eOut[c] += static_cast<double>(ob[c][i]) * ob[c][i];
		}
		QueryPerformanceCounter(&t1);
		double cpu = static_cast<double>(t1.QuadPart - t0.QuadPart) / fq.QuadPart / (blocks * block / 48000.0);
		for (size_t c = 0; c < ob.size(); c++)
		{
			wchar_t line[128];
			double ref = eIn[c < eIn.size() ? c : 0];
			swprintf_s(line, L"out\t%zu\t%.2f dB (vs input)", c, 10 * std::log10((eOut[c] + 1e-30) / (ref + 1e-30)));
			Out(line);
		}
		wchar_t line[64];
		swprintf_s(line, L"cpu\t%.2f%%", cpu * 100);
		Out(line);
		Out(p.Failed() ? L"error\tplug-in crashed or failed while processing (passed through)" : L"ok");
		return p.Failed() ? 1 : 0;
	}
	Out(L"error\tunknown command");
	return 2;
}
