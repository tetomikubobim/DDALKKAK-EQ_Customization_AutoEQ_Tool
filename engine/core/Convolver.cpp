#include "Convolver.h"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace ddk
{
static const double kPi = 3.14159265358979323846;

// ---------- 뒷부분 단: 지연 2S 의 균일 분할 overlap-save, 일을 S 샘플에 나눠서 ----------
// 블록 k 가 차면(시각 T) 그 계산을 [T, T+S) 동안 호출마다 조금씩 하고, 결과는 [T+S, T+2S) 에 내보냄.
// 그래서 한 호출에 몰리는 일이 없음 (작은 장치 주기에서도 최악 블록이 평균과 비슷).
struct Convolver::Level
{
	int S = 0, N = 0, bins = 0, parts = 0, pos = 0, head = 0;
	int skip = 0;   // 앞쪽 빈 분할 수: IR 안 위치 off 가 2S 보다 크면 (off - 2S) / S 만큼 더 늦춤
	RealFft fft;
	std::vector<std::vector<std::complex<double>>> H, fdl;
	std::vector<std::complex<double>> acc;
	std::vector<double> win, jobWin, tmp, out, next;
	// 일 나누기: [0, F) = 정방향 FFT 단계, 다음 macTasks 개 = 분할 곱셈 (하나씩), 마지막 F 개 = 역방향 FFT 단계.
	// FFT 도 단계로 쪼개서 큰 단(8192 점)이 한 호출에 몰리지 않음 — 일이 비슷한 조각 수십 개를 블록에 고르게.
	int F = 0, macTasks = 0, tasks = 0, doneTasks = 0;
	bool job = false;

	void Init(const double* ir, size_t len, int size, size_t off)
	{
		S = size;
		N = 2 * S;
		bins = S + 1;
		skip = static_cast<int>((off - 2 * static_cast<size_t>(S)) / static_cast<size_t>(S));
		parts = skip + static_cast<int>((len + S - 1) / S);
		fft.Init(N);
		H.assign(parts, std::vector<std::complex<double>>(bins));
		tmp.assign(N, 0.0);
		for (int p = skip; p < parts; p++)
		{
			std::fill(tmp.begin(), tmp.end(), 0.0);
			size_t st = static_cast<size_t>(p - skip) * S;
			size_t n = (std::min)(static_cast<size_t>(S), len - st);
			std::copy(ir + st, ir + st + n, tmp.begin());
			fft.Forward(tmp.data(), H[p].data());
		}
		fdl.assign(parts, std::vector<std::complex<double>>(bins));
		acc.assign(bins, 0.0);
		win.assign(N, 0.0);
		jobWin.assign(N, 0.0);
		out.assign(S, 0.0);
		next.assign(S, 0.0);
		F = fft.Steps();
		macTasks = parts - skip;
		tasks = F + macTasks + F;
		Reset();
	}
	void Reset()
	{
		for (auto& f : fdl)
			std::fill(f.begin(), f.end(), std::complex<double>(0.0));
		std::fill(win.begin(), win.end(), 0.0);
		std::fill(out.begin(), out.end(), 0.0);
		std::fill(next.begin(), next.end(), 0.0);
		pos = head = 0;
		job = false;
		doneTasks = 0;
	}
	void Task(int t)
	{
		if (t < F)
		{
			if (t == 0)
			{
				head = (head + 1) % parts;
				std::fill(acc.begin(), acc.end(), std::complex<double>(0.0));
			}
			fft.ForwardStep(t, jobWin.data(), fdl[head].data());
		}
		else if (t < F + macTasks)
		{
			int j = skip + (t - F);
			const std::complex<double>* xs = fdl[(head - j + parts) % parts].data();
			const std::complex<double>* h = H[j].data();
			for (int b = 0; b < bins; b++)
				acc[b] += xs[b] * h[b];
		}
		else
		{
			int st = t - F - macTasks;
			fft.InverseStep(st, acc.data(), tmp.data());
			if (st == F - 1)
				std::copy(tmp.begin() + S, tmp.end(), next.begin());
		}
	}
	void RunUntil(int target)
	{
		while (job && doneTasks < target)
			Task(doneTasks++);
	}
	// in: 원래 입력, y: 결과에 더함
	void Process(const double* in, double* y, int n)
	{
		int done = 0;
		while (done < n)
		{
			int k = (std::min)(n - done, S - pos);
			std::copy(in + done, in + done + k, win.begin() + S + pos);
			for (int i = 0; i < k; i++)
				y[done + i] += out[pos + i];
			pos += k;
			done += k;
			// 지금까지 지난 몫만큼 일을 해 둠 (블록 끝 전에 모두 끝나게)
			RunUntil(static_cast<int>((static_cast<long long>(tasks) * pos + S - 1) / S));
			if (pos < S)
				continue;
			pos = 0;
			RunUntil(tasks);        // (혹시 남았으면) 이전 블록 일 끝내기
			if (job)
				out.swap(next);     // 다음 S 샘플 동안 내보낼 것
			std::copy(win.begin(), win.end(), jobWin.begin());
			std::copy(win.begin() + S, win.end(), win.begin());
			job = true;             // 방금 찬 블록의 일 시작
			doneTasks = 0;
		}
	}
};

Convolver::Convolver() = default;
Convolver::~Convolver() = default;
Convolver::Convolver(Convolver&&) noexcept = default;
Convolver& Convolver::operator=(Convolver&&) noexcept = default;

// ---------- 분할 컨볼루션 ----------
void Convolver::Init(const std::vector<double>& irFull, int block)
{
	levels_.clear();
	B_ = NextPow2((std::max)(block, 16));
	// 단 나누기: 머리 [0, 4B), 단 i (크기 S_i, S_1 = 2B, ×4 씩, 최대 16384) 는 [2 S_i, 2 S_{i+1}), 마지막 단은 끝까지.
	// 단의 지연(2S)이 IR 안 위치와 같거나 작아서 전체로는 지연 없음. 짧은 IR 은 머리만.
	const int kMaxLevel = 4096;
	std::vector<double> headIr = irFull;
	if (B_ < kMaxLevel && irFull.size() > static_cast<size_t>(8 * B_))
	{
		size_t off = static_cast<size_t>(4 * B_);
		headIr.assign(irFull.begin(), irFull.begin() + off);
		int S = 2 * B_;
		while (off < irFull.size())
		{
			size_t end = S >= kMaxLevel ? irFull.size() : (std::min)(irFull.size(), 4 * off);
			auto lv = std::make_unique<Level>();
			lv->Init(irFull.data() + off, end - off, S, off);
			levels_.push_back(std::move(lv));
			off = end;
			S = (std::min)(4 * S, kMaxLevel);   // off 는 늘 S 의 배수이고 2S 이상
		}
		dry_.assign(static_cast<size_t>(B_), 0.0);
	}
	const std::vector<double>& ir = headIr;
	N_ = 2 * B_;
	bins_ = B_ + 1;
	parts_ = ir.empty() ? 0 : static_cast<int>((ir.size() + B_ - 1) / B_);
	fft_.Init(N_);
	H_.assign(parts_, std::vector<std::complex<double>>(bins_));
	std::vector<double> tmp(N_);
	for (int p = 0; p < parts_; p++)
	{
		std::fill(tmp.begin(), tmp.end(), 0.0);
		size_t start = static_cast<size_t>(p) * B_;
		size_t n = (std::min)(static_cast<size_t>(B_), ir.size() - start);
		std::copy(ir.begin() + start, ir.begin() + start + n, tmp.begin());
		fft_.Forward(tmp.data(), H_[p].data());
	}
	fdl_.assign(parts_, std::vector<std::complex<double>>(bins_));
	acc_.assign(bins_, 0.0);
	X_.assign(bins_, 0.0);
	Y_.assign(bins_, 0.0);
	win_.assign(N_, 0.0);
	out_.assign(N_, 0.0);
	Reset();
}

void Convolver::Reset()
{
	for (auto& l : levels_)
		l->Reset();
	for (auto& f : fdl_)
		std::fill(f.begin(), f.end(), std::complex<double>(0.0));
	std::fill(acc_.begin(), acc_.end(), std::complex<double>(0.0));
	std::fill(win_.begin(), win_.end(), 0.0);
	head_ = 0;
	pos_ = 0;
}

void Convolver::Process(double* x, int frames)
{
	if (parts_ == 0)
	{
		std::fill(x, x + frames, 0.0);
		return;
	}
	int done = 0;
	while (done < frames)
	{
		int n = (std::min)(frames - done, B_ - pos_);
		if (!levels_.empty())
			std::copy(x + done, x + done + n, dry_.begin());
		Segment(x + done, n);
		for (auto& l : levels_)
			l->Process(dry_.data(), x + done, n);
		done += n;
	}
}

void Convolver::Segment(double* x, int n)
{
	std::copy(x, x + n, win_.begin() + B_ + pos_);
	fft_.Forward(win_.data(), X_.data());
	const std::complex<double>* h0 = H_[0].data();
	for (int k = 0; k < bins_; k++)
		Y_[k] = acc_[k] + X_[k] * h0[k];
	fft_.Inverse(Y_.data(), out_.data());
	std::copy(out_.begin() + B_ + pos_, out_.begin() + B_ + pos_ + n, x);
	pos_ += n;
	if (pos_ < B_)
		return;
	// 블록 완성: 스펙트럼 저장, 창 밀기, 다음 블록용 나머지 분할 합 계산
	pos_ = 0;
	if (parts_ > 1)
	{
		head_ = (head_ + 1) % parts_;
		fdl_[head_] = X_;
	}
	std::copy(win_.begin() + B_, win_.end(), win_.begin());
	std::fill(win_.begin() + B_, win_.end(), 0.0);
	std::fill(acc_.begin(), acc_.end(), std::complex<double>(0.0));
	for (int j = 1; j < parts_; j++)
	{
		const std::complex<double>* xs = fdl_[(head_ - (j - 1) + parts_) % parts_].data();
		const std::complex<double>* h = H_[j].data();
		for (int k = 0; k < bins_; k++)
			acc_[k] += xs[k] * h[k];
	}
}

// ---------- WAV ----------
static uint32_t U32(const unsigned char* p) { return p[0] | (p[1] << 8) | (p[2] << 16) | (static_cast<uint32_t>(p[3]) << 24); }
static uint16_t U16(const unsigned char* p) { return static_cast<uint16_t>(p[0] | (p[1] << 8)); }

bool ReadWav(const std::wstring& path, WavData& out, std::wstring& err)
{
	FILE* f = nullptr;
	if (_wfopen_s(&f, path.c_str(), L"rb") != 0 || !f)
	{
		err = L"cannot open " + path;
		return false;
	}
	std::vector<unsigned char> b;
	fseek(f, 0, SEEK_END);
	long size = ftell(f);
	fseek(f, 0, SEEK_SET);
	if (size < 12 || size > 512L * 1024 * 1024)
	{
		fclose(f);
		err = L"not a WAV file (size) " + path;
		return false;
	}
	b.resize(static_cast<size_t>(size));
	size_t got = fread(b.data(), 1, b.size(), f);
	fclose(f);
	if (got != b.size() || memcmp(b.data(), "RIFF", 4) != 0 || memcmp(b.data() + 8, "WAVE", 4) != 0)
	{
		err = L"only WAV (RIFF) impulse responses are supported: " + path;
		return false;
	}
	int tag = 0, ch = 0, bits = 0, align = 0;
	double rate = 0;
	const unsigned char* data = nullptr;
	size_t dataLen = 0;
	size_t i = 12;
	while (i + 8 <= b.size())
	{
		uint32_t len = U32(&b[i + 4]);
		const unsigned char* c = &b[i + 8];
		size_t avail = b.size() - (i + 8);
		if (memcmp(&b[i], "fmt ", 4) == 0 && len >= 16 && avail >= 16)
		{
			tag = U16(c);
			ch = U16(c + 2);
			rate = U32(c + 4);
			align = U16(c + 12);
			bits = U16(c + 14);
			if (tag == 0xFFFE && len >= 40 && avail >= 40)
				tag = U16(c + 24);   // EXTENSIBLE: 하위 형식 GUID 앞 2바이트
		}
		else if (memcmp(&b[i], "data", 4) == 0)
		{
			data = c;
			dataLen = (std::min)(static_cast<size_t>(len), avail);
		}
		i += 8 + static_cast<size_t>(len) + (len & 1);
	}
	if (!data || ch <= 0 || rate <= 0 || align <= 0)
	{
		err = L"broken WAV header: " + path;
		return false;
	}
	int bytes = bits / 8;
	bool pcm = tag == 1 && (bits == 16 || bits == 24 || bits == 32 || bits == 8);
	bool flt = tag == 3 && (bits == 32 || bits == 64);
	if (!(pcm || flt) || align < bytes * ch)
	{
		err = L"unsupported WAV sample format (tag " + std::to_wstring(tag) + L", " + std::to_wstring(bits) + L" bit): " + path;
		return false;
	}
	size_t frames = dataLen / align;
	out.channels = ch;
	out.sampleRate = rate;
	out.data.assign(ch, std::vector<double>(frames));
	for (size_t n = 0; n < frames; n++)
		for (int c = 0; c < ch; c++)
		{
			const unsigned char* p = data + n * align + static_cast<size_t>(c) * bytes;
			double v;
			if (flt && bits == 32)
			{
				float x;
				memcpy(&x, p, 4);
				v = x;
			}
			else if (flt)
				memcpy(&v, p, 8);
			else if (bits == 8)
				v = (p[0] - 128) / 128.0;
			else if (bits == 16)
				v = static_cast<int16_t>(U16(p)) / 32768.0;
			else if (bits == 24)
			{
				int32_t s = (p[0] << 8) | (p[1] << 16) | (static_cast<int32_t>(p[2]) << 24);
				v = (s >> 8) / 8388608.0;
			}
			else
				v = static_cast<int32_t>(U32(p)) / 2147483648.0;
			out.data[c][n] = std::isfinite(v) ? v : 0.0;
		}
	return true;
}

int TrimSilentTail(WavData& w, double belowDb)
{
	double peak = 0;
	size_t len = 0;
	for (auto& c : w.data)
	{
		len = (std::max)(len, c.size());
		for (double v : c)
			peak = (std::max)(peak, std::fabs(v));
	}
	if (peak <= 0 || len == 0)
		return 0;
	double th = peak * std::pow(10.0, -belowDb / 20.0);
	size_t last = 0;
	for (auto& c : w.data)
		for (size_t n = c.size(); n-- > 0;)
			if (std::fabs(c[n]) > th)
			{
				last = (std::max)(last, n + 1);
				break;
			}
	for (auto& c : w.data)
		c.resize(last);
	return static_cast<int>(len - last);
}

// ---------- 샘플레이트 변환 ----------
static double BesselI0(double x)
{
	double s = 1, t = 1;
	for (int k = 1; k < 50; k++)
	{
		t *= (x / (2 * k)) * (x / (2 * k));
		s += t;
		if (t < 1e-17 * s)
			break;
	}
	return s;
}

// ln|H| (S, 칸 M/2+1 개) → 같은 크기의 최소위상 임펄스 응답 (M 샘플)
static std::vector<double> MinPhase(RealFft& fft, std::vector<std::complex<double>>& S)
{
	const int M = fft.Size();
	std::vector<double> c(M);
	fft.Inverse(S.data(), c.data());   // 실수 켑스트럼
	for (int n = 1; n < M / 2; n++)    // 인과 쪽으로 접기
		c[n] *= 2;
	for (int n = M / 2 + 1; n < M; n++)
		c[n] = 0;
	fft.Forward(c.data(), S.data());
	for (auto& s : S)
		s = std::exp(s);
	fft.Inverse(S.data(), c.data());
	return c;
}

namespace
{
// 샘플레이트 변환용 저역 통과 (카이저 창 sinc). 시간 · 차단은 입력 샘플 기준
struct ResampleKernel
{
	static constexpr double kBeta = 9.0;
	double fc, W, i0b = BesselI0(kBeta);
	int grid;                         // 최소위상 표: 입력 샘플 하나를 이만큼 나눔 (낮은 쪽 레이트의 한 샘플을 64 로)
	std::vector<double> table;         // 최소위상일 때만: d = 0 … 2W

	explicit ResampleKernel(double r)
		: fc(0.5 * (std::min)(1.0, r) * 0.96), W(48.0 / (std::min)(1.0, r)),
		  grid((std::max)(8, static_cast<int>(std::ceil(64 * (std::min)(1.0, r))))) {}

	double Linear(double d) const      // d = -W … W
	{
		double u = d / W;
		if (u <= -1 || u >= 1)
			return 0;
		double a = 2 * fc * d;
		double sinc = a == 0 ? 1.0 : std::sin(kPi * a) / (kPi * a);
		return 2 * fc * sinc * BesselI0(kBeta * std::sqrt(1 - u * u)) / i0b;
	}

	void MakeMinPhase()
	{
		const int half = static_cast<int>(std::ceil(W * grid)), len = 2 * half;
		const int M = NextPow2(len) * 4;
		RealFft fft(M);
		std::vector<double> p(M, 0.0);
		for (int i = 0; i < len; i++)
			p[i] = Linear(static_cast<double>(i - half) / grid) / grid;
		std::vector<std::complex<double>> S(M / 2 + 1);
		fft.Forward(p.data(), S.data());
		for (auto& s : S)
			s = {std::log((std::max)(std::abs(s), 1e-5)), 0.0};   // -100 dB 아래는 평평하게 (깊을수록 더 늦어짐)
		table = MinPhase(fft, S);
		table.resize(len + 1);
		const int fade = len / 8;
		for (int i = 0; i <= fade; i++)
			table[len - fade + i] *= 0.5 * (1 + std::cos(kPi * i / fade));
		for (double& v : table)
			v *= grid;
	}

	double Causal(double d) const      // d = 0 … 2W
	{
		double at = d * grid;
		size_t i = static_cast<size_t>(at);
		return i + 1 < table.size() ? table[i] + (at - i) * (table[i + 1] - table[i]) : 0.0;
	}
};
}  // namespace

std::vector<double> ResampleIr(const std::vector<double>& x, double from, double to, bool minPhase)
{
	if (x.empty() || from <= 0 || to <= 0 || from == to)
		return x;
	const double r = to / from;
	ResampleKernel kernel(r);
	if (minPhase)
		kernel.MakeMinPhase();
	const double before = minPhase ? 2 * kernel.W : kernel.W, after = minPhase ? 0 : kernel.W;   // 출력 한 점이 보는 입력: t-before … t+after
	size_t outLen = static_cast<size_t>(std::ceil((x.size() + before) * r));   // 끝 꼬리까지
	std::vector<double> y(outLen);
	const long long n = static_cast<long long>(x.size());
	for (size_t m = 0; m < outLen; m++)
	{
		double t = m / r;
		long long k0 = (std::max)(static_cast<long long>(std::ceil(t - before)), 0LL);
		long long k1 = (std::min)(static_cast<long long>(std::floor(t + after)), n - 1);
		double acc = 0;
		for (long long k = k0; k <= k1; k++)
			acc += x[static_cast<size_t>(k)] * (minPhase ? kernel.Causal(t - k) : kernel.Linear(t - k));
		y[m] = acc / r;   // 필터 응답(합)이 그대로 남게
	}
	return y;
}

bool ResampleCutsStart(const WavData& w, double to)
{
	if (w.sampleRate <= 0 || to <= 0 || w.sampleRate == to)
		return false;
	const double r = to / w.sampleRate;
	ResampleKernel kernel(r);
	std::vector<double> all;
	double top = 0;
	for (auto& x : w.data)
	{
		double e = 0;
		for (double v : x)
			e += v * v;
		all.push_back(e);
		top = (std::max)(top, e);
	}
	for (size_t c = 0; c < w.data.size(); c++)
	{
		auto& x = w.data[c];
		if (all[c] <= top * 1e-10)
			continue;   // 사실상 빈 채널
		double cut = 0;
		for (int m = 1; m < kernel.W * r; m++)   // 0번 앞에 나와야 할 샘플들
		{
			double t = -m / r, acc = 0;
			for (size_t k = 0; k < x.size() && k < t + kernel.W; k++)
				acc += x[k] * kernel.Linear(t - static_cast<double>(k));
			cut += acc * acc / (r * r);
		}
		if (cut > 1e-5 * all[c] / r)
			return true;
	}
	return false;
}

// ---------- GraphicEQ ----------
double GraphicEqDb(const std::vector<std::pair<double, double>>& nodes, double f)
{
	if (nodes.empty())
		return 0;
	if (f <= nodes.front().first)
		return nodes.front().second;
	if (f >= nodes.back().first)
		return nodes.back().second;
	for (size_t i = 1; i < nodes.size(); i++)
		if (f <= nodes[i].first)
		{
			double f0 = nodes[i - 1].first, f1 = nodes[i].first;
			if (f1 <= f0 || f0 <= 0)
				return nodes[i].second;
			double t = std::log(f / f0) / std::log(f1 / f0);
			return nodes[i - 1].second + t * (nodes[i].second - nodes[i - 1].second);
		}
	return nodes.back().second;
}

std::vector<double> GraphicEqFir(const std::vector<std::pair<double, double>>& nodesIn, double fs, int taps)
{
	auto nodes = nodesIn;
	std::stable_sort(nodes.begin(), nodes.end(), [](auto& a, auto& b) { return a.first < b.first; });
	const int M = NextPow2(taps) * 4;   // 켑스트럼 겹침을 줄이려 크게
	RealFft fft(M);
	const int bins = M / 2 + 1;
	std::vector<std::complex<double>> S(bins);
	for (int k = 0; k < bins; k++)
	{
		double f = k * fs / M;
		double db = GraphicEqDb(nodes, f > 0 ? f : 1e-9);
		S[k] = {db * std::log(10.0) / 20.0, 0.0};   // ln|H|
	}
	std::vector<double> h = MinPhase(fft, S);
	h.resize(taps);
	int fade = taps / 8;   // 끝을 부드럽게 (반쪽 해닝)
	for (int i = 0; i < fade; i++)
		h[taps - fade + i] *= 0.5 * (1 + std::cos(kPi * (i + 1) / fade));
	return h;
}
}  // namespace ddk
