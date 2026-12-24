// 스템 분리 프로그램: 엔진이 공유 메모리(apo/StemShm.h)에 쓴 소리를 GPU 로 드럼 · 베이스 · 나머지 · 보컬(· 기타 · 피아노)로 나눠 돌려줌.
//   DdkStem run <모델 폴더> [--devices id,id] [--adapter N] [--six]   앱이 켜 둠. 표준 입력이 닫히면 끝남
//   DdkStem bench <모델 폴더> [--adapter N] [--six]           속도만 재기
//   DdkStem align <모델 폴더> [--adapter N]                   노래방 글자 맞추기: 보컬 16 kHz → 소리(음소)마다의 확률 (RunAlign)
//   DdkStem file <모델 폴더> <in.f32> <out.f32> <rate> <delay ms>   파일로 실시간 흉내 (시험용, 인터리브 2채널 → 12채널)
// 표준 입력: "devices id,id"  (바꾸기) · "quit"
// 표준 출력 (UTF-8, 탭 구분): gpu 이름 MB · loading · ready ms · stat 장치 ms 최대ms 간격ms 앞보기ms 늦은프레임 켜짐 늦춤ms · slow ms · unsupported 이름 · error 글
//   · voc 장치 앞ms 간격ms "dB×10 ..."  (보컬 크기, 첫 값이 지금부터 앞ms 뒤에 들림 — 앱의 가사 자동 싱크용)
//
// --six = 여섯 갈래 모델(htdemucs_6s). 없으면 네 갈래(htdemucs), 기타 · 피아노 자리는 0.
// 모델 = HTDemucs (Meta, MIT). 7.8초 창을 조금씩 밀면서 창의 끝부분만 씀 → 늦춤 = 간격 + 앞보기 + 계산 시간.
// STFT 는 여기서 하고 신경망만 ONNX Runtime + DirectML 로 (그래프 묶기를 켜면 답이 틀려서 끔).
#include "../apo/StemShm.h"
#include "../core/Fft.h"
#include "../core/Text.h"

#include <windows.h>
#include <dxgi1_6.h>
#include <fcntl.h>
#include <io.h>
#include <mmsystem.h>

#define ORT_API_MANUAL_INIT
#include "dml_provider_factory.h"

#include <algorithm>
#include <cmath>
#include <complex>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <numeric>
#include <string>
#include <thread>
#include <vector>

using namespace ddk;

namespace
{
const int kRate = 44100, kWin = 343980, kHop = 1024, kFft = 4096, kBins = kFft / 2, kFrames = 336;
const int kKeep = 100;                        // 모델이 내놓는 뒤쪽 프레임
const int kMaxRegion = kWin - 236 * kHop - 1536;   // 되돌릴 수 있는 끝부분 (2.28초)
const int kFade = 882;                        // 이어 붙이는 길이 (20 ms)
const double kPi = 3.14159265358979323846;

void Out(const std::wstring& s)
{
	static std::mutex m;
	std::lock_guard<std::mutex> lock(m);
	const std::string u = ToUtf8(s + L"\n");
	fwrite(u.data(), 1, u.size(), stdout);
	fflush(stdout);
}

double NowMs()
{
	static LARGE_INTEGER f = [] { LARGE_INTEGER x; QueryPerformanceFrequency(&x); return x; }();
	LARGE_INTEGER t;
	QueryPerformanceCounter(&t);
	return 1000.0 * static_cast<double>(t.QuadPart) / static_cast<double>(f.QuadPart);
}

// ---------------- 그래픽 카드 고르기 ----------------
struct Adapter
{
	int index = -1;
	std::wstring name;
	uint64_t vram = 0;
};

Adapter PickAdapter(int wanted)
{
	Adapter best;
	IDXGIFactory1* fac = nullptr;
	if (FAILED(CreateDXGIFactory1(__uuidof(IDXGIFactory1), reinterpret_cast<void**>(&fac))))
		return best;
	IDXGIAdapter1* a = nullptr;
	for (UINT i = 0; fac->EnumAdapters1(i, &a) == S_OK; i++)
	{
		DXGI_ADAPTER_DESC1 d;
		const bool ok = SUCCEEDED(a->GetDesc1(&d)) && !(d.Flags & DXGI_ADAPTER_FLAG_SOFTWARE);
		a->Release();
		if (!ok || (wanted >= 0 && static_cast<int>(i) != wanted))
			continue;
		if (best.index < 0 || d.DedicatedVideoMemory > best.vram)
			best = {static_cast<int>(i), d.Description, d.DedicatedVideoMemory};
	}
	fac->Release();
	return best;
}

// ---------------- 신경망 ----------------
class Net
{
public:
	~Net()
	{
		if (!ort_)
			return;
		if (session_) ort_->ReleaseSession(session_);
		if (mem_) ort_->ReleaseMemoryInfo(mem_);
		if (env_) ort_->ReleaseEnv(env_);
	}

	bool Load(const std::wstring& model, int adapter, int sources, std::wstring& err)
	{
		sources_ = sources;
		wchar_t exe[MAX_PATH];
		GetModuleFileNameW(nullptr, exe, MAX_PATH);
		const std::wstring dir = DirOf(exe);
		// DirectML 을 먼저: Windows 에 든 예전 것 대신 옆에 둔 것
		if (!LoadLibraryExW((dir + L"\\DirectML.dll").c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH))
			return Fail(err, L"DirectML.dll not found");
		HMODULE h = LoadLibraryExW((dir + L"\\onnxruntime.dll").c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
		if (!h)
			return Fail(err, L"onnxruntime.dll not found");
		auto base = reinterpret_cast<const OrtApiBase*(ORT_API_CALL*)()>(reinterpret_cast<void*>(GetProcAddress(h, "OrtGetApiBase")));
		ort_ = base ? base()->GetApi(ORT_API_VERSION) : nullptr;
		if (!ort_)
			return Fail(err, L"onnxruntime.dll version mismatch");
		OrtSessionOptions* so = nullptr;
		const void* dml = nullptr;
		bool ok = Ok(ort_->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "ddk", &env_), err) && Ok(ort_->DisableTelemetryEvents(env_), err) &&
			Ok(ort_->CreateSessionOptions(&so), err) && Ok(ort_->DisableMemPattern(so), err) &&
			Ok(ort_->SetSessionExecutionMode(so, ORT_SEQUENTIAL), err) && Ok(ort_->SetIntraOpNumThreads(so, 2), err) &&
			Ok(ort_->AddSessionConfigEntry(so, "ep.dml.disable_graph_fusion", "1"), err) &&
			Ok(ort_->AddSessionConfigEntry(so, "session.intra_op.allow_spinning", "0"), err) &&
			Ok(ort_->GetExecutionProviderApi("DML", ORT_API_VERSION, &dml), err) &&
			Ok(static_cast<const OrtDmlApi*>(dml)->SessionOptionsAppendExecutionProvider_DML(so, adapter), err) &&
			Ok(ort_->CreateSession(env_, model.c_str(), so, &session_), err) &&
			Ok(ort_->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &mem_), err);
		if (so)
			ort_->ReleaseSessionOptions(so);
		return ok;
	}

	// mix [2][kWin], mag [4][kBins][kFrames] → spec [갈래×4][kBins][kKeep], wave [갈래×2][kKeep*kHop]
	bool Run(std::vector<float>& mix, std::vector<float>& mag, std::vector<float>& spec, std::vector<float>& wave, std::wstring& err)
	{
		const int64_t a[] = {1, 2, kWin}, b[] = {1, 4, kBins, kFrames}, c[] = {1, 4 * sources_, kBins, kKeep}, d[] = {1, 2 * sources_, kKeep * kHop};
		OrtValue *in[2] = {}, *out[2] = {};
		auto tensor = [&](std::vector<float>& v, const int64_t* shape, size_t n, OrtValue** t) {
			return Ok(ort_->CreateTensorWithDataAsOrtValue(mem_, v.data(), v.size() * sizeof(float), shape, n,
				ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, t), err);
		};
		const char* inNames[] = {"mix", "mag"};
		const char* outNames[] = {"spec", "wave"};
		const bool ok = tensor(mix, a, 3, &in[0]) && tensor(mag, b, 4, &in[1]) && tensor(spec, c, 4, &out[0]) &&
			tensor(wave, d, 3, &out[1]) && Ok(ort_->Run(session_, nullptr, inNames, in, 2, outNames, 2, out), err);
		for (OrtValue* v : {in[0], in[1], out[0], out[1]})
			if (v)
				ort_->ReleaseValue(v);
		return ok;
	}

	// 글자 맞추기 모델 (wav2vec2, 0.02초마다 음소 392개): x (16 kHz) → [T][ids + 1] 로그 확률, 마지막 칸은 그때 가장 큰 것
	bool RunLetters(std::vector<float>& x, const std::vector<int32_t>& ids, std::vector<float>& out, uint32_t& frames, std::wstring& err)
	{
		const int64_t shape[] = {1, static_cast<int64_t>(x.size())};
		OrtValue *in = nullptr, *y = nullptr;
		OrtTensorTypeAndShapeInfo* info = nullptr;
		const char *inName = "input_values", *outName = "logits";
		int64_t d[3] = {};
		size_t n = 0;
		float* p = nullptr;
		bool ok = Ok(ort_->CreateTensorWithDataAsOrtValue(mem_, x.data(), x.size() * sizeof(float), shape, 2,
				ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in), err) &&
			Ok(ort_->Run(session_, nullptr, &inName, &in, 1, &outName, 1, &y), err) &&
			Ok(ort_->GetTensorTypeAndShape(y, &info), err) && Ok(ort_->GetDimensionsCount(info, &n), err);
		if (ok)
			ok = n == 3 ? Ok(ort_->GetDimensions(info, d, 3), err) && Ok(ort_->GetTensorMutableData(y, reinterpret_cast<void**>(&p)), err)
						: Fail(err, L"unexpected model output");
		if (ok)
		{
			const size_t t = static_cast<size_t>(d[1]), v = static_cast<size_t>(d[2]), k = ids.size() + 1;
			frames = static_cast<uint32_t>(t);
			out.assign(t * k, 0.0f);
			for (size_t i = 0; i < t; i++, p += v)
			{
				const float top = *std::max_element(p, p + v);
				double sum = 0;
				for (size_t j = 0; j < v; j++)
					sum += std::exp(static_cast<double>(p[j] - top));
				const float ln = static_cast<float>(std::log(sum));
				for (size_t j = 0; j + 1 < k; j++)
					out[i * k + j] = ids[j] >= 0 && static_cast<size_t>(ids[j]) < v ? p[ids[j]] - top - ln : -100.0f;
				out[i * k + k - 1] = -ln;
			}
		}
		if (info) ort_->ReleaseTensorTypeAndShapeInfo(info);
		if (in) ort_->ReleaseValue(in);
		if (y) ort_->ReleaseValue(y);
		return ok;
	}

private:
	static bool Fail(std::wstring& err, const std::wstring& s)
	{
		err = s;
		return false;
	}
	bool Ok(OrtStatus* st, std::wstring& err)
	{
		if (!st)
			return true;
		const char* m = ort_->GetErrorMessage(st);
		int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, m, -1, nullptr, 0);
		const UINT cp = n > 0 ? CP_UTF8 : CP_ACP;   // Windows 오류 글은 시스템 글자표로 옴
		n = MultiByteToWideChar(cp, 0, m, -1, nullptr, 0);
		std::wstring w(static_cast<size_t>((std::max)(n, 1)), L'\0');
		MultiByteToWideChar(cp, 0, m, -1, &w[0], n);
		err = w.c_str();
		for (wchar_t& c : err)
			if (c == L'\n' || c == L'\r' || c == L'\t')
				c = L' ';
		ort_->ReleaseStatus(st);
		return false;
	}
	const OrtApi* ort_ = nullptr;
	OrtEnv* env_ = nullptr;
	OrtSession* session_ = nullptr;
	OrtMemoryInfo* mem_ = nullptr;
	int sources_ = 4;
};

// ---------------- 창 하나 → 스템 끝부분 ----------------
class Separator
{
public:
	Net net;
	const int channels;   // 갈래 × 좌우 (8 또는 12)
	explicit Separator(int sources) : channels(sources * 2), hann_(kFft), mix_(2 * kWin), mag_(4ull * kBins * kFrames),
		spec_(4ull * sources * kBins * kKeep), wave_(2ull * sources * kKeep * kHop)
	{
		for (int i = 0; i < kFft; i++)
			hann_[i] = 0.5 - 0.5 * std::cos(2 * kPi * i / kFft);
	}

	// x[2]: kWin 샘플. out[kStemChannels]: 끝 region 샘플 (kMaxRegion 까지). 모델에 없는 갈래는 0
	bool Run(const float* const x[2], int region, std::vector<float> out[kStemChannels], std::wstring& err)
	{
		double sq = 0, peak = 0;
		for (int c = 0; c < 2; c++)
			for (int i = 0; i < kWin; i++)
				sq += static_cast<double>(x[c][i]) * x[c][i], peak = (std::max)(peak, static_cast<double>(std::fabs(x[c][i])));
		for (int s = 0; s < kStemChannels; s++)
			out[s].assign(static_cast<size_t>(region), 0.0f);
		if (!(peak > 1e-5) || !std::isfinite(sq))   // 조용함 → GPU 를 안 씀
			return true;
		const double g = std::sqrt(sq / (2.0 * kWin)) + 1e-8;
		const float inv = static_cast<float>(1.0 / g);
		for (int c = 0; c < 2; c++)
			for (int i = 0; i < kWin; i++)
				mix_[static_cast<size_t>(c) * kWin + i] = x[c][i] * inv;
		std::thread other([&] { Stft(1); });
		Stft(0);
		other.join();
		if (!net.Run(mix_, mag_, spec_, wave_, err))
			return false;
		std::vector<std::thread> th;
		for (int t = 1; t < channels / 2; t++)
			th.emplace_back([&, t] { for (int s = t * 2; s < t * 2 + 2; s++) Istft(s, region, g, out[s]); });
		for (int s = 0; s < 2; s++)
			Istft(s, region, g, out[s]);
		for (auto& t : th)
			t.join();
		return true;
	}

private:
	void Stft(int c)
	{
		RealFft fft(kFft);
		std::vector<double> f(kFft);
		std::vector<std::complex<double>> X(kBins + 1);
		const float* x = mix_.data() + static_cast<size_t>(c) * kWin;
		float* re = mag_.data() + static_cast<size_t>(c) * 2 * kBins * kFrames;
		float* im = re + static_cast<size_t>(kBins) * kFrames;
		for (int j = 0; j < kFrames; j++)
		{
			const int at = j * kHop - 1536;
			for (int i = 0; i < kFft; i++)
			{
				int k = at + i;   // 양 끝은 거울처럼 (모델이 배운 대로)
				k = k < 0 ? -k : k >= kWin ? 2 * (kWin - 1) - k : k;
				f[i] = x[k] * hann_[i];
			}
			fft.Forward(f.data(), X.data());
			for (int b = 0; b < kBins; b++)
			{
				re[static_cast<size_t>(b) * kFrames + j] = static_cast<float>(X[b].real() * (1.0 / 64));   // 1/sqrt(4096)
				im[static_cast<size_t>(b) * kFrames + j] = static_cast<float>(X[b].imag() * (1.0 / 64));
			}
		}
	}

	void Istft(int s, int region, double g, std::vector<float>& out)
	{
		RealFft fft(kFft);
		std::vector<double> f(kFft), acc(static_cast<size_t>(region), 0.0);
		std::vector<std::complex<double>> X(kBins + 1);
		const float* re = spec_.data() + static_cast<size_t>(s) * 2 * kBins * kKeep;
		const float* im = re + static_cast<size_t>(kBins) * kKeep;
		const int from = kWin - region;
		for (int j = 0; j < kKeep; j++)
		{
			const int at = (kFrames - kKeep + j) * kHop - 1536 - from;
			if (at + kFft <= 0)
				continue;
			for (int b = 0; b < kBins; b++)
				X[b] = {re[static_cast<size_t>(b) * kKeep + j], im[static_cast<size_t>(b) * kKeep + j]};
			X[0] = X[0].real();
			X[kBins] = 0;
			fft.Inverse(X.data(), f.data());
			for (int i = (std::max)(0, -at); i < kFft && at + i < region; i++)
				acc[static_cast<size_t>(at) + i] += f[i] * hann_[i];
		}
		const float* w = wave_.data() + static_cast<size_t>(s + 1) * kKeep * kHop - region;
		for (int i = 0; i < region; i++)
			out[static_cast<size_t>(i)] = static_cast<float>((acc[static_cast<size_t>(i)] * (64.0 / 1.5) + w[i]) * g);
	}

	std::vector<double> hann_;
	std::vector<float> mix_, mag_, spec_, wave_;
};

// ---------------- 샘플레이트 바꾸기 (자리를 그대로 지킴: 나오는 k 번째 = 들어온 k·M/L 자리) ----------------
class Resampler
{
public:
	void Init(int from, int to)
	{
		const int g = std::gcd(from, to);
		L_ = to / g;
		M_ = from / g;
		same_ = L_ == 1 && M_ == 1;
		if (same_)
		{
			half_ = 0;
			return;
		}
		const double cut = (std::min)(1.0, static_cast<double>(to) / from) * 0.97;   // 들어오는 쪽 나이퀴스트 기준
		half_ = static_cast<int>(std::ceil(32 / cut));
		table_.assign(static_cast<size_t>(L_) * 2 * half_, 0.0f);
		for (int p = 0; p < L_; p++)
		{
			double sum = 0;
			std::vector<double> h(static_cast<size_t>(2 * half_));
			for (int i = 0; i < 2 * half_; i++)
			{
				const double t = (i - half_ + 1) - static_cast<double>(p) / L_;
				const double u = t / half_;
				const double win = std::fabs(u) >= 1 ? 0 : 0.42 + 0.5 * std::cos(kPi * u) + 0.08 * std::cos(2 * kPi * u);
				const double x = kPi * cut * t;
				h[static_cast<size_t>(i)] = (std::fabs(x) < 1e-12 ? 1.0 : std::sin(x) / x) * win;
				sum += h[static_cast<size_t>(i)];
			}
			for (int i = 0; i < 2 * half_; i++)
				table_[static_cast<size_t>(p) * 2 * half_ + i] = static_cast<float>(h[static_cast<size_t>(i)] / sum);
		}
	}
	// k 번째를 만들려면 들어온 것이 이 자리까지 (끝 빼고) 있어야 함
	int64_t Need(int64_t k) const { return same_ ? k + 1 : k * M_ / L_ + half_ + 1; }
	int64_t First(int64_t in) const { return (in * L_ + M_ - 1) / M_; }   // 들어온 in 자리부터의 첫 k
	template <class Get>
	float At(int64_t k, Get get) const
	{
		if (same_)
			return get(k);
		const int64_t n = k * M_ / L_;
		const float* h = &table_[static_cast<size_t>(k * M_ % L_) * 2 * half_];
		float y = 0;
		for (int i = 0; i < 2 * half_; i++)
			y += h[i] * get(n + i - half_ + 1);
		return y;
	}

private:
	int64_t L_ = 1, M_ = 1;
	int half_ = 0;
	bool same_ = true;
	std::vector<float> table_;
};

// 계산 시간과 늦춤에서 간격 · 앞보기 정하기 (44.1 kHz 샘플)
struct Plan
{
	int hop = 10 * kHop, ahead = 0;
	bool late = false;   // 늦춤이 계산 시간보다 짧음
};

Plan MakePlan(double delaySec, double runMs)
{
	Plan p;
	const double run = runMs / 1000;
	delaySec = (std::min)(delaySec, 2.0);   // 더 늦춘 만큼은 스템이 미리 도착함 (노래방이 글자를 맞추는 데 씀)
	const double hop = (std::max)({run * 1.3, delaySec * 0.4, 0.2});
	p.hop = (std::max)(1, static_cast<int>(std::ceil(hop * kRate / kHop))) * kHop;
	const double ahead = delaySec - static_cast<double>(p.hop) / kRate - run * 1.35 - 0.035;   // 0.035 = 샘플레이트 변환 · 끝맺음 여유
	p.late = ahead < 0;
	p.ahead = (std::max)(0, (std::min)(static_cast<int>(ahead * kRate), kMaxRegion - p.hop - kFade - kHop));
	return p;
}

// ---------------- 스트림 하나 (장치마다) ----------------
class Stream
{
public:
	void Reset(int rate, int64_t base)
	{
		rate_ = rate;
		toModel_.Init(rate, kRate);
		toDevice_.Init(kRate, rate);
		base_ = base;
		pos44_ = toModel_.First(base);
		lastE_ = done44_ = pos44_;
		outPos_ = base;
		for (auto& h : hist_)
			h.assign(kHist, 0.0f);
		for (auto& s : stem_)
			s.assign(kHist, 0.0f);
		for (auto& a : ahead_)
			a.clear();
	}

	// 들어온 것 → 44.1 kHz. get(채널, 자리)
	template <class Get>
	void Feed(int64_t writePos, Get get)
	{
		while (toModel_.Need(pos44_) <= writePos)
		{
			for (int c = 0; c < 2; c++)
				hist_[c][static_cast<size_t>(pos44_ % kHist)] = toModel_.At(pos44_, [&](int64_t i) { return i < base_ ? 0.0f : get(c, i); });
			pos44_++;
		}
	}

	bool Due(const Plan& p) const { return pos44_ - lastE_ >= p.hop; }

	// 한 번 나누고, 끝난 부분을 put(채널, 자리, 값) 으로. 반환 = 스템이 끝까지 된 자리 (장치 프레임)
	template <class Put>
	bool Run(Separator& sep, const Plan& p, Put put, int64_t& stemPos, std::wstring& err)
	{
		const int64_t e = lastE_ + (pos44_ - lastE_) / kHop * kHop;   // 밀렸으면 건너뛰어 가장 새 자리로
		const int64_t end = (std::max)(done44_, e - p.ahead);
		int64_t from = done44_;
		const int64_t oldest = e - (kMaxRegion - kHop);
		if (from < oldest)
			from = oldest;   // 너무 밀림: 빈 곳은 0 (엔진은 원음으로)
		const int region = static_cast<int>(e - from);
		std::vector<float> x[2];
		for (int c = 0; c < 2; c++)
		{
			x[c].resize(kWin);
			for (int i = 0; i < kWin; i++)
			{
				const int64_t k = e - kWin + i;
				x[c][static_cast<size_t>(i)] = k < 0 || k < pos44_ - kHist ? 0.0f : hist_[c][static_cast<size_t>(k % kHist)];
			}
		}
		const float* px[2] = {x[0].data(), x[1].data()};
		if (region > 0 && !sep.Run(px, region, out_, err))
			return false;
		for (int s = 0; s < kStemChannels; s++)
		{
			for (int64_t k = done44_; k < from; k++)
				stem_[s][static_cast<size_t>(k % kHist)] = 0;
			for (int64_t k = from; k < end; k++)
			{
				float v = out_[s][static_cast<size_t>(k - from)];
				const int64_t a = k - done44_;   // 앞 조각이 내다본 것과 이어 붙임
				if (a < static_cast<int64_t>(ahead_[s].size()))
				{
					const double t = 0.5 - 0.5 * std::cos(kPi * (static_cast<double>(a) + 0.5) / static_cast<double>(ahead_[s].size()));
					v = static_cast<float>(v * t + ahead_[s][static_cast<size_t>(a)] * (1 - t));
				}
				stem_[s][static_cast<size_t>(k % kHist)] = v;
			}
			const int64_t keep = std::min<int64_t>(kFade, e - end);
			ahead_[s].assign(static_cast<size_t>(std::max<int64_t>(keep, 0)), 0.0f);
			for (int64_t k = 0; k < keep; k++)
				ahead_[s][static_cast<size_t>(k)] = out_[s][static_cast<size_t>(end + k - from)];
		}
		done44_ = end;
		lastE_ = e;
		while (toDevice_.Need(outPos_) <= done44_)
		{
			for (int s = 0; s < kStemChannels; s++)
				put(s, outPos_, toDevice_.At(outPos_, [&](int64_t i) { return i < 0 ? 0.0f : stem_[s][static_cast<size_t>(i % kHist)]; }));
			outPos_++;
		}
		stemPos = outPos_;
		return true;
	}

private:
	static const int64_t kHist = 1 << 19;   // 44.1 kHz 에서 11.9초
	int rate_ = 48000;
	Resampler toModel_, toDevice_;
	std::vector<float> hist_[2], stem_[kStemChannels], ahead_[kStemChannels], out_[kStemChannels];
	int64_t base_ = 0, pos44_ = 0, lastE_ = 0, done44_ = 0, outPos_ = 0;
};

// ---------------- 장치 하나의 공유 메모리 ----------------
struct Device
{
	std::wstring id;
	HANDLE map = nullptr;
	StemShm* shm = nullptr;
	uint64_t gen = 0;
	int64_t read = 0;
	Stream stream;

	bool Open()
	{
		if (shm)
			return true;
		for (const wchar_t* ns : {L"Global\\", L"Local\\"})
		{
			map = OpenFileMappingW(FILE_MAP_READ | FILE_MAP_WRITE, FALSE, (std::wstring(ns) + L"DDALKKAK_EQ_stem_" + id).c_str());
			if (map)
				break;
		}
		if (!map)
			return false;
		shm = static_cast<StemShm*>(MapViewOfFile(map, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, sizeof(StemShm)));
		if (!shm || shm->magic.load() != kStemMagic || shm->version != kStemVersion)
		{
			Close();
			return false;
		}
		gen = 0;
		return true;
	}
	void Close()
	{
		if (shm)
		{
			if (shm->magic.load() == kStemMagic)
				shm->ready.store(0);
			UnmapViewOfFile(shm);
			shm = nullptr;
		}
		if (map)
			CloseHandle(map), map = nullptr;
	}
};

std::mutex g_mutex;
std::vector<std::wstring> g_devices;
std::atomic<bool> g_quit{false};

void SetDevices(const std::wstring& list)
{
	std::vector<std::wstring> ids;
	for (auto& s : Split(list, L','))
	{
		std::wstring id;
		for (wchar_t c : s)
			if (iswalnum(c) || c == L'-')
				id += static_cast<wchar_t>(towlower(c));
		if (!id.empty())
			ids.push_back(id);
	}
	std::lock_guard<std::mutex> lock(g_mutex);
	g_devices = ids;
}

void ReadStdin()
{
	char line[8192];
	while (fgets(line, sizeof(line), stdin))
	{
		const std::wstring s = Trim(FromUtf8(line));
		if (StartsWith(s, L"devices"))
			SetDevices(s.substr(7));
		else if (s == L"quit")
			break;
	}
	g_quit = true;   // 앱이 꺼지면 표준 입력이 닫힘
}

std::wstring Ms(double v) { return FormatNumber(std::round(v * 10) / 10); }

// 몇 번 돌려 보고 한 번 걸리는 시간 (ms, 가운데 값)
bool WarmUp(Separator& sep, double& ms, std::wstring& err)
{
	std::vector<float> n[2], out[kStemChannels];
	uint32_t r = 1;
	for (auto& v : n)
	{
		v.resize(kWin);
		for (float& x : v)
			r = r * 1664525u + 1013904223u, x = (static_cast<float>(r >> 8) / 8388608.0f - 1.0f) * 0.1f;
	}
	const float* px[2] = {n[0].data(), n[1].data()};
	std::vector<double> t;
	for (int i = 0; i < 8; i++)
	{
		const double a = NowMs();
		if (!sep.Run(px, 20000, out, err))
			return false;
		if (i >= 2)
			t.push_back(NowMs() - a);
		if (i == 2 && t[0] > 4000)
			break;   // 너무 느림 (내장 그래픽 등) → 더 안 재도 됨
		if (g_quit)
			return false;
	}
	std::sort(t.begin(), t.end());
	ms = t[t.size() / 2];
	return true;
}

// 방금 쓴 스템 [from, to) 의 보컬(네 번째 갈래, 채널 6 · 7) 크기를 50 ms 마다. 엔진이 원음을 늦추는 중이면 그만큼 늦게 들림
void VocalLevels(Device& d, int64_t from, int64_t to, uint32_t rate)
{
	StemShm* s = d.shm;
	const int step = static_cast<int>(rate / 20);
	if (to - from < step || to - from > kStemRing / 2)
		return;
	const int64_t w = static_cast<int64_t>(s->writePos.load(std::memory_order_acquire));
	const int64_t delay = s->active.load() ? static_cast<int64_t>(s->delayFrames.load()) : 0;
	std::wstring line = L"voc\t" + d.id + L"\t" + Ms(static_cast<double>(from + delay - w) * 1000.0 / rate) + L"\t" + Ms(step * 1000.0 / rate) + L"\t";
	for (int64_t k = from; k + step <= to; k += step)
	{
		double sq = 0;
		for (int64_t i = k; i < k + step; i++)
			for (int c = 6; c < 8; c++)
			{
				const double v = s->stem[c][i & (kStemRing - 1)];
				sq += v * v;
			}
		line += std::to_wstring(std::lround(100 * std::log10(sq / (2.0 * step) + 1e-12))) + (k + 2 * step <= to ? L" " : L"");
	}
	Out(line);
}

int RunLive(Separator& sep, double runMs)
{
	std::vector<std::unique_ptr<Device>> devs;
	double lastScan = -1e9, lastStat = NowMs(), worst = 0;
	int failures = 0;
	timeBeginPeriod(1);
	while (!g_quit)
	{
		const double now = NowMs();
		if (now - lastScan > 250)
		{
			lastScan = now;
			std::vector<std::wstring> want;
			{
				std::lock_guard<std::mutex> lock(g_mutex);
				want = g_devices;
			}
			for (size_t i = devs.size(); i-- > 0;)
				if (std::find(want.begin(), want.end(), devs[i]->id) == want.end())
					devs[i]->Close(), devs.erase(devs.begin() + static_cast<std::ptrdiff_t>(i));
			for (auto& id : want)
				if (std::none_of(devs.begin(), devs.end(), [&](auto& d) { return d->id == id; }))
				{
					devs.push_back(std::make_unique<Device>());
					devs.back()->id = id;
				}
			for (auto& d : devs)
				if (d->Open())
				{
					d->shm->helperTick.store(GetTickCount64());
					d->shm->ready.store(1);
				}
		}
		bool busy = false;
		for (auto& d : devs)
		{
			StemShm* s = d->shm;
			if (!s)
				continue;
			const uint64_t gen = s->gen.load(std::memory_order_acquire);
			const uint32_t rate = s->sampleRate.load();
			if (gen == 0 || rate < 8000 || rate > 192000)
				continue;
			int64_t w = static_cast<int64_t>(s->writePos.load(std::memory_order_acquire));
			if (gen != d->gen || w - d->read > kStemRing - static_cast<int64_t>(rate) / 4)   // 새 스트림 · 너무 밀림
			{
				const int64_t base = gen != d->gen && w < kStemRing / 2 ? 0 : w;
				d->gen = gen;
				d->stream.Reset(static_cast<int>(rate), base);
				d->read = base;
				s->stemPos.store(static_cast<uint64_t>(base));
				s->stemGen.store(gen);
			}
			if (!s->wanted.load() || w <= d->read)
				continue;
			d->stream.Feed(w, [&](int c, int64_t i) { const float v = s->in[c][i & (kStemRing - 1)]; return std::isfinite(v) ? v : 0.0f; });
			d->read = w;
			const double delay = static_cast<double>(s->delayFrames.load()) / rate;
			const Plan plan = MakePlan(delay, runMs);
			if (!d->stream.Due(plan))
				continue;
			const double a = NowMs();
			int64_t pos = 0;
			const int64_t was = static_cast<int64_t>(s->stemPos.load());
			std::wstring err;
			if (!d->stream.Run(sep, plan, [&](int c, int64_t i, float v) { s->stem[c][i & (kStemRing - 1)] = std::isfinite(v) ? v : 0.0f; }, pos, err))
			{
				Out(L"error\t" + err);
				if (++failures >= 3)
				{
					for (auto& x : devs)
						x->Close();
					timeEndPeriod(1);
					return 3;
				}
				continue;
			}
			failures = 0;
			s->stemPos.store(static_cast<uint64_t>(pos), std::memory_order_release);
			s->helperTick.store(GetTickCount64());
			VocalLevels(*d, was, pos, rate);
			const double ms = NowMs() - a;
			if (ms > 15)   // 조용해서 안 돌린 것은 빼고
				runMs += (ms - runMs) * (ms > runMs ? 0.3 : 0.05);   // 느려지면 빨리, 빨라지면 천천히 따라감
			worst = (std::max)(worst, ms);
			busy = true;
			if (now - lastStat > 1000)
			{
				lastStat = now;
				Out(L"stat\t" + d->id + L"\t" + Ms(ms) + L"\t" + Ms(worst) + L"\t" + Ms(plan.hop * 1000.0 / kRate) + L"\t" +
					Ms(plan.ahead * 1000.0 / kRate) + L"\t" + std::to_wstring(s->missed.load()) + L"\t" +
					(plan.late ? L"2" : s->active.load() ? L"1" : L"0") + L"\t" + Ms(delay * 1000));
				worst = 0;
			}
		}
		if (!busy)
			Sleep(3);
	}
	for (auto& d : devs)
		d->Close();
	timeEndPeriod(1);
	return 0;
}

// 표준 입력: u32 샘플 수 · u32 음소 수 · i32 음소들 · f32 샘플들 (16 kHz, 되풀이). 표준 출력: 'ready' 줄 뒤로 물음마다 u32 프레임 수 · f32 계산 ms ·
// f32 [프레임][음소 수 + 1]. 못 했으면 프레임 0. 입력이 닫히면 끝남
int RunAlign(Net& net)
{
	_setmode(_fileno(stdin), _O_BINARY);
	std::vector<float> x(16000 * 12), y;   // 앱이 보내는 길이 그대로: 그래픽 카드가 처음 본 길이만 미리 준비해 둠 (다르면 5배 느림)
	std::vector<int32_t> ids{0};
	uint32_t frames = 0;
	std::wstring err;
	for (size_t i = 0; i < x.size(); i++)
		x[i] = static_cast<float>(std::sin(0.05 * static_cast<double>(i)));
	if (!net.RunLetters(x, ids, y, frames, err))
	{
		Out(L"error\t" + err);
		return 3;
	}
	Out(L"ready");
	_setmode(_fileno(stdout), _O_BINARY);
	for (uint32_t head[2]; fread(head, 4, 2, stdin) == 2;)
	{
		if (head[0] < 400 || head[0] > 16000 * 30 || head[1] < 1 || head[1] > 512)
			return 2;
		x.resize(head[0]);
		ids.resize(head[1]);
		if (fread(ids.data(), 4, ids.size(), stdin) != ids.size() || fread(x.data(), 4, x.size(), stdin) != x.size())
			break;
		const double a = NowMs();
		if (!net.RunLetters(x, ids, y, frames, err))
			frames = 0, y.clear();
		const float ms = static_cast<float>(NowMs() - a);
		fwrite(&frames, 4, 1, stdout);
		fwrite(&ms, 4, 1, stdout);
		fwrite(y.data(), 4, y.size(), stdout);
		fflush(stdout);
	}
	return 0;
}

int RunFile(Separator& sep, double runMs, const wchar_t* in, const wchar_t* outPath, int rate, double delayMs)
{
	FILE* f = nullptr;
	if (_wfopen_s(&f, in, L"rb") != 0 || !f)
		return 2;
	std::vector<float> x;
	float buf[8192];
	for (size_t n; (n = fread(buf, 4, 8192, f)) > 0;)
		x.insert(x.end(), buf, buf + n);
	fclose(f);
	const int64_t frames = static_cast<int64_t>(x.size() / 2);
	std::vector<float> y(static_cast<size_t>(frames) * kStemChannels, 0.0f);
	const Plan plan = MakePlan(delayMs / 1000, runMs);
	Stream st;
	st.Reset(rate, 0);
	int64_t pos = 0;
	std::wstring err;
	for (int64_t w = 0; w < frames;)
	{
		w = (std::min)(frames, w + rate / 100);
		st.Feed(w, [&](int c, int64_t i) { return x[static_cast<size_t>(i) * 2 + c]; });
		if (st.Due(plan) && !st.Run(sep, plan, [&](int c, int64_t i, float v) { if (i < frames) y[static_cast<size_t>(i) * kStemChannels + c] = v; }, pos, err))
		{
			Out(L"error\t" + err);
			return 3;
		}
	}
	if (_wfopen_s(&f, outPath, L"wb") != 0 || !f)
		return 2;
	fwrite(y.data(), 4, y.size(), f);
	fclose(f);
	Out(L"file\t" + std::to_wstring(frames) + L"\t" + std::to_wstring(pos) + L"\t" + Ms(plan.hop * 1000.0 / kRate) + L"\t" + Ms(plan.ahead * 1000.0 / kRate));
	return 0;
}
}  // namespace

int wmain(int argc, wchar_t** argv)
{
	if (argc < 3)
	{
		Out(L"usage: DdkStem run|bench|file|align <model dir> ...");
		return 2;
	}
	const std::wstring mode = argv[1], dir = argv[2];
	int adapter = -1;
	for (int i = 3; i + 1 < argc; i++)
		if (std::wstring(argv[i]) == L"--adapter")
			adapter = _wtoi(argv[i + 1]);
		else if (std::wstring(argv[i]) == L"--devices")
			SetDevices(argv[i + 1]);
	const bool six = std::any_of(argv + 3, argv + argc, [](const wchar_t* a) { return std::wstring(a) == L"--six"; });
	if (mode == L"run")
		std::thread(ReadStdin).detach();
	SetPriorityClass(GetCurrentProcess(), mode == L"align" ? BELOW_NORMAL_PRIORITY_CLASS : ABOVE_NORMAL_PRIORITY_CLASS);
	const Adapter gpu = PickAdapter(adapter);
	if (gpu.index < 0)
	{
		Out(L"error\tno GPU");
		return 1;
	}
	Out(L"gpu\t" + gpu.name + L"\t" + std::to_wstring(gpu.vram >> 20));
	if (gpu.vram < (1ull << 30) && adapter < 0)   // 내장 그래픽: 몇 초씩 걸리거나 아예 안 끝남
	{
		Out(L"unsupported\t" + gpu.name);
		return 1;
	}
	Out(L"loading");
	if (mode == L"align")
	{
		Net net;
		std::wstring err;
		int code = 1;
		if (net.Load(dir + L"\\letters_q4f16.onnx", gpu.index, 0, err))
			code = RunAlign(net);
		else
			Out(L"error\t" + err);
		fflush(stdout);
		TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));   // 드라이버 쪽 정리에서 멈추지 않게
	}
	auto sep = std::make_unique<Separator>(six ? 6 : 4);
	std::wstring err;
	double ms = 0;
	if (!sep->net.Load(dir + (six ? L"\\htdemucs_6s_core.onnx" : L"\\htdemucs_core.onnx"), gpu.index, six ? 6 : 4, err) || !WarmUp(*sep, ms, err))
	{
		if (!err.empty())
			Out(L"error\t" + err);
		fflush(stdout);
		TerminateProcess(GetCurrentProcess(), g_quit ? 0 : 1);   // 드라이버 쪽 정리에서 멈추지 않게
	}
	if (ms > 1200)   // 가장 길게 늦춰도 못 따라감
	{
		Out(L"slow\t" + Ms(ms));
		fflush(stdout);
		TerminateProcess(GetCurrentProcess(), 1);
	}
	Out(L"ready\t" + Ms(ms));
	int code = 0;
	if (mode == L"run")
		code = RunLive(*sep, ms);
	else if (mode == L"file" && argc >= 7)
		code = RunFile(*sep, ms, argv[3], argv[4], _wtoi(argv[5]), _wtof(argv[6]));
	fflush(stdout);
	TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));
	return code;
}
