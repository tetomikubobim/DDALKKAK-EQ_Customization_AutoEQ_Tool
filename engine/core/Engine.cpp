#include "Engine.h"

#include "Biquad.h"
#include "Convolver.h"
#include "Limiter.h"
#include "Loudness.h"
#include "Vital.h"
#include "../vst/Plugin.h"
#include "Text.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>

namespace ddk
{
struct Engine::Stage
{
	virtual ~Stage() = default;
	virtual void Run(std::vector<std::vector<double>>& buf, int frames) = 0;
	virtual void Reset() {}
};

namespace
{
using Buffers = std::vector<std::vector<double>>;

struct GainStage : Engine::Stage
{
	std::vector<int> ch;
	double g = 1;
	void Run(Buffers& buf, int frames) override
	{
		for (int c : ch)
		{
			double* x = buf[c].data();
			for (int i = 0; i < frames; i++)
				x[i] *= g;
		}
	}
};

// 같은 채널 묶음에 이어지는 바이쿼드는 한 체인으로 묶음
struct BiquadStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<BiquadCoeffs> sections;
	BiquadChain chain;
	void Init() { chain.Set(sections, static_cast<int>(ch.size())); }
	void Run(Buffers& buf, int frames) override
	{
		for (size_t k = 0; k < ch.size(); k++)
			chain.Process(static_cast<int>(k), buf[ch[k]].data(), frames);
	}
	void Reset() override { chain.Reset(); }
};

struct IirStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<double> b, a;
	IirFilter f;
	void Init() { f.Set(b, a, static_cast<int>(ch.size())); }
	void Run(Buffers& buf, int frames) override
	{
		for (size_t k = 0; k < ch.size(); k++)
			f.Process(static_cast<int>(k), buf[ch[k]].data(), frames);
	}
	void Reset() override { Init(); }
};

struct DelayStage : Engine::Stage
{
	std::vector<int> ch;
	int len = 1;
	std::vector<std::vector<double>> ring;
	int pos = 0;
	void Init() { ring.assign(ch.size(), std::vector<double>(static_cast<size_t>(len), 0.0)); }
	void Run(Buffers& buf, int frames) override
	{
		int p = pos;
		for (size_t k = 0; k < ch.size(); k++)
		{
			double* x = buf[ch[k]].data();
			double* r = ring[k].data();
			p = pos;
			for (int i = 0; i < frames; i++)
			{
				double y = r[p];
				r[p] = x[i];
				x[i] = y;
				if (++p == len)
					p = 0;
			}
		}
		pos = p;
	}
	void Reset() override { Init(), pos = 0; }
};

struct CopyStage : Engine::Stage
{
	std::vector<CopyAssign> assigns;
	Buffers tmp;   // 대입마다 결과 (줄 앞 시점의 신호로 계산한 뒤 한꺼번에 씀)
	void Init(int maxFrames) { tmp.assign(assigns.size(), std::vector<double>(static_cast<size_t>(maxFrames), 0.0)); }
	void Run(Buffers& buf, int frames) override
	{
		for (size_t a = 0; a < assigns.size(); a++)
		{
			double* t = tmp[a].data();
			std::fill(t, t + frames, 0.0);
			for (const CopyTerm& term : assigns[a].terms)
			{
				if (term.source < 0)
				{
					for (int i = 0; i < frames; i++)
						t[i] += term.factor;
				}
				else
				{
					const double* s = buf[term.source].data();
					const double f = term.factor;
					for (int i = 0; i < frames; i++)
						t[i] += f * s[i];
				}
			}
		}
		for (size_t a = 0; a < assigns.size(); a++)
			std::copy(tmp[a].begin(), tmp[a].begin() + frames, buf[assigns[a].target].begin());
	}
};

// 채널마다 컨볼버 (Convolution · MultiConvolution · GraphicEQ)
struct ConvStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<std::unique_ptr<Convolver>> conv;
	size_t longest = 0;   // 가장 긴 IR (꼬리 계산용)
	void Run(Buffers& buf, int frames) override
	{
		for (size_t k = 0; k < ch.size(); k++)
			conv[k]->Process(buf[ch[k]].data(), frames);
	}
	void Reset() override
	{
		for (auto& c : conv)
			c->Reset();
	}
};

// VST3 플러그인: 입력 칸 ← 채널, 출력 칸 → 채널 (칸 = 플러그인 버스의 채널)
struct VstStage : Engine::Stage
{
	std::unique_ptr<Plugin> plugin;
	std::vector<int> inMap, outMap;   // 칸 → 엔진 채널 (-1 = 조용히 / 버림)
	std::vector<std::vector<float>> in, out;
	std::vector<const float*> inPtr;
	std::vector<float*> outPtr;
	void Init(int maxFrames)
	{
		in.assign(inMap.size(), std::vector<float>(static_cast<size_t>(maxFrames), 0.0f));
		out.assign(outMap.size(), std::vector<float>(static_cast<size_t>(maxFrames), 0.0f));
		inPtr.clear();
		outPtr.clear();
		for (auto& b : in)
			inPtr.push_back(b.data());
		for (auto& b : out)
			outPtr.push_back(b.data());
	}
	void Run(Buffers& buf, int frames) override
	{
		for (size_t k = 0; k < inMap.size(); k++)
		{
			float* d = in[k].data();
			if (inMap[k] < 0)
				std::fill(d, d + frames, 0.0f);
			else
			{
				const double* x = buf[static_cast<size_t>(inMap[k])].data();
				for (int i = 0; i < frames; i++)
					d[i] = static_cast<float>(x[i]);
			}
		}
		plugin->Process(inPtr.data(), outPtr.data(), frames);
		for (size_t k = 0; k < outMap.size(); k++)
		{
			if (outMap[k] < 0)
				continue;
			double* x = buf[static_cast<size_t>(outMap[k])].data();
			const float* y = out[k].data();
			for (int i = 0; i < frames; i++)
				x[i] = y[i];
		}
	}
};

// 라우드니스 보정: 볼륨이 바뀌면 표에서 새 게인을 찾아 초당 60 dB 로 따라감 (딱딱 끊기지 않게)
struct LoudnessStage : Engine::Stage
{
	static const int kN = LoudnessTable::kFilters;
	static const int kChunk = 64;
	std::vector<int> ch;
	LoudnessTable table;
	const std::atomic<float>* const* volume = nullptr;   // 엔진이 들고 있는 포인터의 주소 (나중에 바뀔 수 있음)
	double step = 0.1;                                   // 한 조각에 움직일 수 있는 볼륨 (dB)
	double cur = std::numeric_limits<double>::quiet_NaN();
	BiquadCoeffs c[kN], from[kN];   // 조각 안에서 from → c 로 샘플마다 이어 감 (계단 잡음 없음)
	double gain = 1, gainFrom = 1;
	std::vector<double> z;   // [채널][필터][2]
	void Init(double fs)
	{
		step = 60.0 * kChunk / fs;
		z.assign(ch.size() * kN * 2, 0.0);
	}
	void Apply(double v)
	{
		cur = v;
		const LoudnessTable::Point p = table.At(v);
		for (int k = 0; k < kN; k++)
			c[k] = table.Design(k, p.gain[k]);
		gain = std::pow(10.0, p.preamp / 20.0);
	}
	void Run(Buffers& buf, int frames) override
	{
		double want = (*volume)->load(std::memory_order_relaxed);
		if (!std::isfinite(want))
			want = table.Reference();
		if (!std::isfinite(cur))
			Apply(want);
		for (int at = 0; at < frames; at += kChunk)
		{
			const int n = (std::min)(kChunk, frames - at);
			const bool moving = cur != want;
			if (moving)
			{
				std::copy(c, c + kN, from);
				gainFrom = gain;
				Apply(std::fabs(want - cur) <= step ? want : cur + (want > cur ? step : -step));
			}
			const double dt = 1.0 / n;
			for (size_t i = 0; i < ch.size(); i++)
			{
				double* x = buf[static_cast<size_t>(ch[i])].data() + at;
				for (int t = 0; t < n; t++)
					x[t] *= moving ? gainFrom + (gain - gainFrom) * (t + 1) * dt : gain;
				for (int k = 0; k < kN; k++)
				{
					const BiquadCoeffs& q = c[k];
					if (q.passThrough)
						continue;
					if (moving)
					{
						const BiquadCoeffs& o = from[k];
						double* m = &z[(i * kN + static_cast<size_t>(k)) * 2];
						for (int t = 0; t < n; t++)
						{
							const double w = (t + 1) * dt, in = x[t];
							const double y = (o.b0 + (q.b0 - o.b0) * w) * in + m[0];
							m[0] = (o.b1 + (q.b1 - o.b1) * w) * in - (o.a1 + (q.a1 - o.a1) * w) * y + m[1];
							m[1] = (o.b2 + (q.b2 - o.b2) * w) * in - (o.a2 + (q.a2 - o.a2) * w) * y;
							x[t] = y;
						}
						continue;
					}
					double* s = &z[(i * kN + static_cast<size_t>(k)) * 2];
					double z1 = s[0], z2 = s[1];
					for (int t = 0; t < n; t++)
					{
						const double in = x[t], y = q.b0 * in + z1;
						z1 = q.b1 * in - q.a1 * y + z2;
						z2 = q.b2 * in - q.a2 * y;
						x[t] = y;
					}
					s[0] = std::fabs(z1) < 1e-30 ? 0.0 : z1;
					s[1] = std::fabs(z2) < 1e-30 ? 0.0 : z2;
				}
			}
		}
	}
	void Reset() override
	{
		std::fill(z.begin(), z.end(), 0.0);
		cur = std::numeric_limits<double>::quiet_NaN();
	}
};

struct VitalStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<double*> ptr;
	VitalProcessor proc;
	const bool* measuring = nullptr;
	void Run(Buffers& buf, int frames) override
	{
		for (size_t i = 0; i < ch.size(); i++)
			ptr[i] = buf[static_cast<size_t>(ch[i])].data();
		proc.Process(ptr.data(), frames, *measuring);
	}
	void Reset() override { proc.Reset(); }
};

struct DeEsserStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<double*> ptr;
	DeEsser proc;
	const bool* measuring = nullptr;
	void Run(Buffers& buf, int frames) override
	{
		if (*measuring)   // 소리에 따라 달라지는 것이라 그래프에는 안 나옴
			return;
		for (size_t i = 0; i < ch.size(); i++)
			ptr[i] = buf[static_cast<size_t>(ch[i])].data();
		proc.Process(ptr.data(), frames);
	}
	void Reset() override { proc.Reset(); }
};

struct BassHarmonicsStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<double*> ptr;
	BassHarmonics proc;
	const bool* measuring = nullptr;
	void Run(Buffers& buf, int frames) override
	{
		for (size_t i = 0; i < ch.size(); i++)
			ptr[i] = buf[static_cast<size_t>(ch[i])].data();
		proc.Process(ptr.data(), frames, *measuring);
	}
	void Reset() override { proc.Reset(); }
};

struct TubeStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<double*> ptr;
	Tube proc;
	const bool* measuring = nullptr;
	void Run(Buffers& buf, int frames) override
	{
		for (size_t i = 0; i < ch.size(); i++)
			ptr[i] = buf[static_cast<size_t>(ch[i])].data();
		proc.Process(ptr.data(), frames, *measuring);   // 배음은 소리에 따라 달라져서 그래프에는 음색만
	}
	void Reset() override { proc.Reset(); }
};

struct KeyShiftStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<double*> ptr;
	KeyShift proc;
	const bool* measuring = nullptr;
	void Run(Buffers& buf, int frames) override
	{
		if (*measuring)   // 음이 옮겨 가는 것이라 그래프에는 안 나옴
			return;
		for (size_t i = 0; i < ch.size(); i++)
			ptr[i] = buf[static_cast<size_t>(ch[i])].data();
		proc.Process(ptr.data(), frames);
	}
	void Reset() override { proc.Reset(); }
};

// 스템 분리 결과를 채널로 옮김 (나누는 일은 DdkStem 프로그램이)
struct StemStage : Engine::Stage
{
	std::vector<int> ch;   // 스템 가상 채널 12개
	int deviceChannels = 2;
	const StemFrame* const* source = nullptr;
	void Run(Buffers& buf, int frames) override
	{
		const StemFrame* f = *source;
		const bool have = f && f->dry;
		if (have)
			for (int c = 0; c < deviceChannels; c++)
				for (int i = 0; i < frames; i++)
					buf[static_cast<size_t>(c)][static_cast<size_t>(i)] = f->dry[static_cast<size_t>(i) * deviceChannels + c];
		for (size_t s = 0; s < ch.size(); s++)
		{
			double* x = buf[static_cast<size_t>(ch[s])].data();
			if (have)
				std::copy(f->stems[s], f->stems[s] + frames, x);
			else
				std::fill(x, x + frames, 0.0);
		}
	}
};

struct LimiterStage : Engine::Stage
{
	std::vector<int> ch;
	std::vector<double*> ptr;
	Limiter lim;
	const bool* measuring = nullptr;
	void Run(Buffers& buf, int frames) override
	{
		for (size_t i = 0; i < ch.size(); i++)
			ptr[i] = buf[static_cast<size_t>(ch[i])].data();
		if (*measuring)
			lim.Bypass(ptr.data(), frames);
		else
			lim.Process(ptr.data(), frames);
	}
	void Reset() override { lim.Reset(); }
};

// 디더: 삼각 분포 잡음(±1 LSB)을 더하고 그 비트로 반올림. 완전한 무음이 0.5초 이어지면 잡음도 멈춤.
struct DitherStage : Engine::Stage
{
	std::vector<int> ch;
	double lsb = 1.0 / 32768;
	bool highPass = false;
	int quietAfter = 24000;
	std::vector<uint32_t> seed;
	std::vector<double> last;
	std::vector<int> quiet;
	void Init(int bits, double fs)
	{
		lsb = std::pow(2.0, 1 - bits);
		quietAfter = static_cast<int>(fs * 0.5);
		seed.resize(ch.size());
		for (size_t i = 0; i < ch.size(); i++)
			seed[i] = 0x9E3779B9u * static_cast<uint32_t>(i + 1);
		last.assign(ch.size(), 0.0);
		quiet.assign(ch.size(), quietAfter);
	}
	static double Rand(uint32_t& s)   // 0~1
	{
		s ^= s << 13;
		s ^= s >> 17;
		s ^= s << 5;
		return s * (1.0 / 4294967296.0);
	}
	void Run(Buffers& buf, int frames) override
	{
		for (size_t i = 0; i < ch.size(); i++)
		{
			double* x = buf[static_cast<size_t>(ch[i])].data();
			uint32_t s = seed[i];
			double prev = last[i];
			int q = quiet[i];
			for (int t = 0; t < frames; t++)
			{
				q = x[t] == 0.0 ? (std::min)(q + 1, quietAfter) : 0;
				if (q >= quietAfter)
					continue;
				const double r = Rand(s);
				const double noise = highPass ? r - prev : r - Rand(s);
				prev = r;
				x[t] = std::floor(x[t] / lsb + noise + 0.5) * lsb;
			}
			seed[i] = s;
			last[i] = prev;
			quiet[i] = q;
		}
	}
};

// 스테레오 → 여러 채널 (STFT). 바탕(주된 소리)/울림(앰비언스) 나누기:
// 주파수마다 L·R 의 상관(코히런스)과 좌우 위치(pan) 를 시간 평균으로 재서, 상관이 크거나 한쪽으로 쏠린 소리 = 주된 소리,
// 상관이 작은 소리 = 울림. 가운데에 있는 주된 소리 → C, 울림 → 옆·뒤·위 (지연으로 서로 덜 닮게), 저역 → LFE.
// 크기 마스크만 곱하므로 위상은 그대로, 에너지는 나눠 갖게 (합 = 원래).
int ConvBlock(int maxFrames)
{
	return NextPow2((std::min)((std::max)(maxFrames, 64), 4096));
}

bool SameChannels(const std::vector<int>& a, const std::vector<int>& b)
{
	return a == b;
}
}  // namespace

Engine::Engine() : ownVolume_(std::numeric_limits<float>::quiet_NaN()) {}
Engine::~Engine() = default;

void Engine::Build(const Program& program, double sampleRate, int maxFrames)
{
	stages_.clear();
	notes_.clear();
	diags_.clear();
	tailFrames_ = 0;
	usesVolume_ = false;
	stemDelayMs_ = 0;
	stemAuto_ = false;
	warmFrames_ = 0;
	levelMatch_ = program.levelMatch;
	wavs_.clear();
	names_ = program.channelNames;
	deviceChannels_ = program.deviceChannels;
	maxFrames_ = maxFrames;
	fs_ = sampleRate;
	buf_.assign(names_.size(), std::vector<double>(static_cast<size_t>(maxFrames), 0.0));

	LoadIrs(program.ops, sampleRate);
	BiquadStage* lastBiquad = nullptr;   // 바로 앞 단계가 같은 채널의 바이쿼드면 이어 붙임
	for (const Op& op : program.ops)
	{
		if (op.kind != Op::Kind::Biquad)
			lastBiquad = nullptr;
		switch (op.kind)
		{
		case Op::Kind::Gain:
		{
			if (op.channels.empty() || op.gainDb == 0)
				break;
			auto s = std::make_unique<GainStage>();
			s->ch = op.channels;
			s->g = std::pow(10.0, op.gainDb / 20.0);
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Biquad:
		{
			if (op.channels.empty())
				break;
			BiquadCoeffs c = DesignBiquad(op.spec, sampleRate);
			if (c.passThrough)
			{
				notes_.push_back(op.source + L":" + std::to_wstring(op.line) +
					L" filter cannot be realised at this sample rate; passing through");
				break;
			}
			if (lastBiquad && SameChannels(lastBiquad->ch, op.channels))
			{
				lastBiquad->sections.push_back(c);
				break;
			}
			auto s = std::make_unique<BiquadStage>();
			s->ch = op.channels;
			s->sections.push_back(c);
			lastBiquad = s.get();
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Iir:
		{
			if (op.channels.empty())
				break;
			auto s = std::make_unique<IirStage>();
			s->ch = op.channels;
			s->b = op.b;
			s->a = op.a;
			s->Init();
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Delay:
		{
			if (op.channels.empty())
				break;
			auto s = std::make_unique<DelayStage>();
			s->ch = op.channels;
			s->len = static_cast<int>(op.delay);
			s->Init();
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Copy:
		{
			auto s = std::make_unique<CopyStage>();
			s->assigns = op.copies;
			s->Init(maxFrames);
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Convolution:
		case Op::Kind::MultiConvolution:
			BuildConvolution(op, maxFrames);
			break;
		case Op::Kind::Vst:
			BuildVst(op, sampleRate, maxFrames);
			break;
		case Op::Kind::Loudness:
		{
			if (op.channels.empty() || op.loudAmount <= 0)
				break;
			auto s = std::make_unique<LoudnessStage>();
			s->ch = op.channels;
			s->table.Build(op.loudPhon, op.loudDb, op.loudAmount, sampleRate);
			s->volume = &volume_;
			s->Init(sampleRate);
			usesVolume_ = true;
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Vital:
		{
			if (op.channels.empty())
				break;
			auto s = std::make_unique<VitalStage>();
			s->ch = op.channels;
			s->ptr.resize(op.channels.size());
			s->measuring = &measuring_;
			std::vector<std::pair<int, int>> pairs;   // 고른 채널 가운데 좌우 짝
			auto find = [&](const wchar_t* name) {
				for (size_t i = 0; i < op.channels.size(); i++)
					if (names_[static_cast<size_t>(op.channels[i])] == name)
						return static_cast<int>(i);
				return -1;
			};
			for (auto& n : {std::make_pair(L"L", L"R"), std::make_pair(L"RL", L"RR"), std::make_pair(L"SL", L"SR")})
				if (find(n.first) >= 0 && find(n.second) >= 0)
					pairs.push_back({find(n.first), find(n.second)});
			s->proc.Init(op.vital, sampleRate, static_cast<int>(op.channels.size()), pairs);
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::DeEsser:
		{
			if (op.channels.empty() || op.deEsser.amount <= 0)
				break;
			auto s = std::make_unique<DeEsserStage>();
			s->ch = op.channels;
			s->ptr.resize(op.channels.size());
			s->measuring = &measuring_;
			s->proc.Init(op.deEsser, sampleRate, static_cast<int>(op.channels.size()));
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::BassHarmonics:
		{
			if (op.channels.empty() || (op.bassHarmonics.amount <= 0 && op.bassHarmonics.original >= 100))
				break;
			auto s = std::make_unique<BassHarmonicsStage>();
			s->ch = op.channels;
			s->ptr.resize(op.channels.size());
			s->measuring = &measuring_;
			s->proc.Init(op.bassHarmonics, sampleRate, static_cast<int>(op.channels.size()));
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Tube:
		{
			if (op.channels.empty() || (op.tube.warm <= 0 && op.tube.clear <= 0))
				break;
			auto s = std::make_unique<TubeStage>();
			s->ch = op.channels;
			s->ptr.resize(op.channels.size());
			s->measuring = &measuring_;
			s->proc.Init(op.tube, sampleRate, static_cast<int>(op.channels.size()));
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::KeyShift:
		{
			if (op.channels.empty())
				break;
			auto s = std::make_unique<KeyShiftStage>();
			s->ch = op.channels;
			s->ptr.resize(op.channels.size());
			s->measuring = &measuring_;
			s->proc.Init(op.semitones, sampleRate, static_cast<int>(op.channels.size()));
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::StemSplit:
		{
			auto s = std::make_unique<StemStage>();
			s->ch = op.channels;
			s->deviceChannels = deviceChannels_;
			s->source = &stemSource_;
			stemDelayMs_ = op.stemDelayMs;
			stemAuto_ = op.stemAuto;
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Limiter:
		{
			auto s = std::make_unique<LimiterStage>();
			for (int c : op.channels)
				if (c < deviceChannels_)
					s->ch.push_back(c);
			if (s->ch.empty())
				break;
			s->ptr.resize(s->ch.size());
			s->measuring = &measuring_;
			s->lim.Init(op.ceilingDb, sampleRate, static_cast<int>(s->ch.size()));
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::Dither:
		{
			auto s = std::make_unique<DitherStage>();
			for (int c : op.channels)
				if (c < deviceChannels_)
					s->ch.push_back(c);
			if (s->ch.empty())
				break;
			s->highPass = op.ditherHighPass;
			s->Init(op.ditherBits, sampleRate);
			stages_.push_back(std::move(s));
			break;
		}
		case Op::Kind::GraphicEq:
		{
			if (op.channels.empty())
				break;
			std::vector<double> fir = GraphicEqFir(op.nodes, sampleRate);
			auto s = std::make_unique<ConvStage>();
			s->longest = fir.size();
			s->ch = op.channels;
			for (size_t k = 0; k < op.channels.size(); k++)
			{
				s->conv.push_back(std::make_unique<Convolver>());
				s->conv.back()->Init(fir, ConvBlock(maxFrames));
			}
			stages_.push_back(std::move(s));
			break;
		}
		default:
			notes_.push_back(op.source + L":" + std::to_wstring(op.line) + L" " + op.command +
				L" is not processed yet (passes through)");
			break;
		}
	}
	// 꼬리 길이: 단계가 이어지므로 더함 (넉넉한 위쪽 한계, 최대 10초)
	double tail = 0;
	bool recursive = false;
	for (auto& s : stages_)
	{
		if (auto* v = dynamic_cast<VitalStage*>(s.get()))
			warmFrames_ = (std::max)(warmFrames_, static_cast<int>(v->proc.WarmMs() * sampleRate / 1000));
		else if (dynamic_cast<BassHarmonicsStage*>(s.get()))
			warmFrames_ = (std::max)(warmFrames_, static_cast<int>(BassHarmonics::kWarmMs * sampleRate / 1000));
		if (auto* b = dynamic_cast<BiquadStage*>(s.get()))
		{
			b->Init();
			recursive = true;
		}
		else if (dynamic_cast<IirStage*>(s.get()) || dynamic_cast<LoudnessStage*>(s.get()) || dynamic_cast<VitalStage*>(s.get()) ||
			dynamic_cast<DeEsserStage*>(s.get()) || dynamic_cast<BassHarmonicsStage*>(s.get()))
			recursive = true;
		else if (auto* d = dynamic_cast<DelayStage*>(s.get()))
			tail += d->len;
		else if (auto* k = dynamic_cast<KeyShiftStage*>(s.get()))
		{
			tail += k->proc.Latency();
			warmFrames_ = (std::max)(warmFrames_, k->proc.Latency());
		}
		else if (auto* t = dynamic_cast<TubeStage*>(s.get()))
		{
			if (!t->proc.Active())
				continue;
			recursive = true;
			tail += Tube::kLatency;
			warmFrames_ = (std::max)(warmFrames_, Tube::kLatency);
		}
		else if (auto* l = dynamic_cast<LimiterStage*>(s.get()))
			tail += l->lim.Delay();
		else if (auto* c = dynamic_cast<ConvStage*>(s.get()))
			tail += static_cast<double>(c->longest);
		else if (auto* v = dynamic_cast<VstStage*>(s.get()))
			tail += v->plugin->Latency() + 2.0 * sampleRate;   // 플러그인 안의 리버브 등 (모름 → 넉넉히)
	}
	if (recursive)
		tail += 0.3 * sampleRate;   // 날카로운 저역 필터의 울림
	tailFrames_ = static_cast<int>((std::min)(tail, 10.0 * sampleRate));
}

void Engine::LoadIrs(const std::vector<Op>& ops, double sampleRate)
{
	auto isConv = [](const Op& op) { return op.kind == Op::Kind::Convolution || op.kind == Op::Kind::MultiConvolution; };
	auto where = [](const Op& op) { return op.source + L":" + std::to_wstring(op.line) + L" " + op.command; };
	bool minPhase = false;   // 하나라도 앞이 잘리면 모두 최소위상으로 — 좌우가 다른 파일이어도 늦는 시간이 같게
	for (const Op& op : ops)
	{
		if (!isConv(op) || wavs_.count(op.file))
			continue;
		auto w = std::make_unique<WavData>();
		std::wstring err;
		if (!ReadWav(op.file, *w, err))
		{
			diags_.push_back({Diagnostic::Level::Error, op.source, op.line, op.command + L": " + err});
			wavs_[op.file] = nullptr;
			continue;
		}
		int cut = TrimSilentTail(*w);
		if (cut > 0)
			notes_.push_back(where(op) + L": dropped " + std::to_wstring(cut) + L" silent samples at the end");
		minPhase = minPhase || ResampleCutsStart(*w, sampleRate);
		wavs_[op.file] = std::move(w);
	}
	for (const Op& op : ops)
	{
		WavData* w = isConv(op) ? wavs_[op.file].get() : nullptr;
		if (!w || w->sampleRate == sampleRate)
			continue;
		for (auto& c : w->data)
			c = ResampleIr(c, w->sampleRate, sampleRate, minPhase);
		notes_.push_back(where(op) + L": impulse response resampled from " + FormatNumber(w->sampleRate) +
			L" to " + FormatNumber(sampleRate) + L" Hz");
		w->sampleRate = sampleRate;
	}
}

void Engine::BuildConvolution(const Op& op, int maxFrames)
{
	const WavData* w = wavs_[op.file].get();   // LoadIrs 가 읽어 둠 (못 읽었으면 없음)
	auto s = std::make_unique<ConvStage>();
	std::wstring where = op.source + L":" + std::to_wstring(op.line);
	if (op.kind == Op::Kind::Convolution)
	{
		if (!w || op.channels.empty() || w->channels == 0)
			return;   // 못 읽으면 통과
		s->ch = op.channels;
		for (size_t k = 0; k < op.channels.size(); k++)   // 파일 채널을 돌아가며
		{
			s->conv.push_back(std::make_unique<Convolver>());
			s->conv.back()->Init(w->data[k % w->channels], ConvBlock(maxFrames));
			s->longest = (std::max)(s->longest, w->data[k % w->channels].size());
		}
	}
	else
	{
		// 파일을 못 읽어도 대상 채널은 만들어 두고 조용히 (뒤 채널 선택이 밀리지 않게)
		for (const CopyAssign& as : op.copies)
		{
			std::vector<double> ir;
			if (w)
				for (const CopyTerm& t : as.terms)
				{
					std::vector<int> idx;
					if (t.source == -2)
						for (int c = 0; c < w->channels; c++)
							idx.push_back(c);
					else
						idx.push_back(t.source);
					for (int i : idx)
					{
						if (i >= w->channels)
						{
							notes_.push_back(where + L" MultiConvolution: file has no channel " + std::to_wstring(i) +
								L" (silence)");
							continue;
						}
						const auto& d = w->data[i];
						if (ir.size() < d.size())
							ir.resize(d.size(), 0.0);
						for (size_t n = 0; n < d.size(); n++)
							ir[n] += t.factor * d[n];
					}
				}
			s->ch.push_back(as.target);
			s->longest = (std::max)(s->longest, ir.size());
			s->conv.push_back(std::make_unique<Convolver>());
			s->conv.back()->Init(ir, ConvBlock(maxFrames));   // 빈 IR → 조용히
		}
	}
	if (!s->ch.empty())
		stages_.push_back(std::move(s));
}

void Engine::BuildVst(const Op& op, double sampleRate, int maxFrames)
{
	auto fail = [&](const std::wstring& msg) {
		diags_.push_back({Diagnostic::Level::Error, op.source, op.line, L"VSTPlugin: " + msg + L" (passing through)"});
	};
	auto s = std::make_unique<VstStage>();
	std::wstring err;
	s->plugin = OpenPlugin(op.file, err);
	if (!s->plugin)
		return fail(err);
	if (!op.vstChunk.empty())
	{
		std::vector<uint8_t> chunk;
		if (!Base64Decode(op.vstChunk, chunk))
			return fail(L"ChunkData is not valid base64");
		if (!s->plugin->SetState(chunk, err))
			return fail(err);
	}
	for (auto& pv : op.vstParams)
		if (!s->plugin->SetParam(pv.first, pv.second, err))
			notes_.push_back(op.source + L":" + std::to_wstring(op.line) + L" VSTPlugin: " + err);
	const std::vector<int>& sel = op.channels;
	const bool contract = op.vstIn != 0;
	int inCh, outCh;
	if (contract)
		inCh = op.vstIn, outCh = op.vstOut;   // -1 = Auto → 플러그인 기본
	else if (op.vstStereoInput && deviceChannels_ > 2)
		inCh = 2, outCh = deviceChannels_;
	else
		inCh = outCh = static_cast<int>(sel.size());
	if (!s->plugin->Prepare(sampleRate, maxFrames, inCh < 0 ? 0 : inCh, outCh < 0 ? 0 : outCh, err))
	{
		// 계약이 없으면 플러그인 기본 채널로 다시: 선택한 채널 앞쪽만 플러그인을 거침
		std::wstring err2;
		if (contract || op.vstStereoInput || !s->plugin->Prepare(sampleRate, maxFrames, 0, 0, err2))
			return fail(err);
		notes_.push_back(op.source + L":" + std::to_wstring(op.line) + L" VSTPlugin " + s->plugin->Name() + L": " + err +
			L" — only the first " + std::to_wstring(s->plugin->OutChannels()) + L" selected channel(s) go through it");
	}
	inCh = s->plugin->InChannels();
	outCh = s->plugin->OutChannels();
	// 칸 → 채널: 채우기 목록 > (계약이면 장치 순서 앞에서부터 | 아니면 선택한 채널 순서)
	auto slots = [&](const std::vector<int>& fillList, int n, bool output) {
		std::vector<int> m;
		if (!fillList.empty())
			return fillList;
		std::vector<int> order;
		if (contract || (op.vstStereoInput && output))
			for (int c = 0; c < deviceChannels_; c++)
				order.push_back(c);
		else
			order = sel;
		for (int k = 0; k < n; k++)
			m.push_back(k < static_cast<int>(order.size()) ? order[static_cast<size_t>(k)] : -1);
		return m;
	};
	s->inMap = slots(op.vstInFill, inCh, false);
	s->outMap = slots(op.vstOutFill, outCh, true);
	s->Init(maxFrames);
	if (s->plugin->Latency() > 0)
		notes_.push_back(op.source + L":" + std::to_wstring(op.line) + L" VSTPlugin " + s->plugin->Name() + L": latency " +
			std::to_wstring(s->plugin->Latency()) + L" samples (other channels are not delayed)");
	stages_.push_back(std::move(s));
}

void Engine::RunStages(int frames)
{
	for (auto& s : stages_)
		s->Run(buf_, frames);
}

void Engine::Reset()
{
	for (auto& s : stages_)
		s->Reset();
}

void Engine::ProcessPlanar(std::vector<std::vector<double>>& channels, int frames)
{
	for (size_t c = 0; c < buf_.size(); c++)
	{
		if (c < channels.size())
			std::copy(channels[c].begin(), channels[c].begin() + frames, buf_[c].begin());
		else
			std::fill(buf_[c].begin(), buf_[c].begin() + frames, 0.0);
	}
	RunStages(frames);
	for (size_t c = 0; c < channels.size() && c < buf_.size(); c++)
		std::copy(buf_[c].begin(), buf_[c].begin() + frames, channels[c].begin());
}

void Engine::Process(const float* in, int inChannels, float* out, int outChannels, int frames)
{
	int done = 0;
	while (done < frames)   // 버퍼보다 긴 블록이 와도 나눠서 처리
	{
		int n = (std::min)(frames - done, maxFrames_);
		const float* src = in + static_cast<size_t>(done) * inChannels;
		for (size_t c = 0; c < buf_.size(); c++)
		{
			double* b = buf_[c].data();
			if (static_cast<int>(c) < inChannels && static_cast<int>(c) < deviceChannels_)
				for (int i = 0; i < n; i++)
					b[i] = src[static_cast<size_t>(i) * inChannels + c];
			else
				std::fill(b, b + n, 0.0);
		}
		RunStages(n);
		// 안전장치: 무한대·NaN 이 나오면 이 블록을 조용히 하고 상태를 비움
		bool bad = false;
		for (int c = 0; c < deviceChannels_ && !bad; c++)
			for (int i = 0; i < n; i++)
				if (!std::isfinite(buf_[c][i]))
				{
					bad = true;
					break;
				}
		if (bad)
		{
			Reset();
			for (int c = 0; c < deviceChannels_; c++)
				std::fill(buf_[c].begin(), buf_[c].begin() + n, 0.0);
		}
		float* dst = out + static_cast<size_t>(done) * outChannels;
		for (int c = 0; c < outChannels; c++)
		{
			if (c < deviceChannels_)
			{
				const double* b = buf_[c].data();
				for (int i = 0; i < n; i++)
					dst[static_cast<size_t>(i) * outChannels + c] = static_cast<float>(b[i]);
			}
			else
				for (int i = 0; i < n; i++)
					dst[static_cast<size_t>(i) * outChannels + c] = 0.0f;
		}
		done += n;
	}
}
}  // namespace ddk
