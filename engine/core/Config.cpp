#include "Config.h"

#include "Expr.h"
#include "Text.h"

#include <algorithm>
#include <cmath>
#include <cwctype>
#include <set>

namespace ddk
{
int Program::errorCount() const
{
	return static_cast<int>(std::count_if(diagnostics.begin(), diagnostics.end(),
		[](const Diagnostic& d) { return d.level == Diagnostic::Level::Error; }));
}

std::vector<std::wstring> ChannelNamesFor(unsigned mask, int count)
{
	// 스피커 마스크 비트 순서 (KSAUDIO_SPEAKER_*): 이름 없는 비트(FLC, FRC)는 번호
	static const wchar_t* bitNames[] = {L"L", L"R", L"C", L"LFE", L"RL", L"RR", nullptr, nullptr, L"RC", L"SL",
		L"SR", L"TC", L"TFL", L"TFC", L"TFR", L"TRL", L"TRC", L"TRR"};
	std::vector<std::wstring> names;
	if (count == 1 && (mask == 0 || mask == 0x4))
	{
		names.push_back(L"C");
		return names;
	}
	for (int bit = 0; bit < 18 && static_cast<int>(names.size()) < count; bit++)
	{
		if (!(mask & (1u << bit)))
			continue;
		names.push_back(bitNames[bit] ? std::wstring(bitNames[bit]) : std::to_wstring(names.size() + 1));
	}
	while (static_cast<int>(names.size()) < count)
		names.push_back(std::to_wstring(names.size() + 1));
	return names;
}

namespace
{
const int kIncludeLimit = 100;

class Loader
{
public:
	Loader(const Context& ctx, Program& prog) : ctx_(ctx), prog_(prog)
	{
		prog_.deviceChannels = ctx.outputChannels;
		prog_.channelNames = ChannelNamesFor(ctx.channelMask, ctx.outputChannels);
		ResetSelection();
		expr_.constants[L"inputChannelCount"] = Value::Number(ctx.inputChannels, true);
		expr_.constants[L"outputChannelCount"] = Value::Number(ctx.outputChannels, true);
		expr_.constants[L"sampleRate"] = Value::Number(ctx.sampleRate, ctx.sampleRate == std::floor(ctx.sampleRate));
		expr_.constants[L"deviceName"] = Value::String(ctx.deviceName);
		expr_.constants[L"connectionName"] = Value::String(ctx.connectionName);
		expr_.constants[L"deviceGuid"] = Value::String(ctx.deviceGuid);
		expr_.constants[L"stage"] = Value::String(ctx.stage);
		deviceString_ = ctx.connectionName + L" " + ctx.deviceName + (ctx.deviceGuid.empty() ? L"" : L" " + ctx.deviceGuid);
		stages_ = {L"post-mix", L"capture"};
	}

	void LoadFile(const std::wstring& path, int depth)
	{
		if (depth > kIncludeLimit)
		{
			Diag(Diagnostic::Level::Error, L"includes are nested more than 100 deep");
			return;
		}
		if (IsNetworkPath(path))
		{
			Diag(Diagnostic::Level::Error, L"network paths are not opened: " + path);
			return;
		}
		std::wstring text;
		if (!ReadTextFile(path, text))
		{
			Diag(Diagnostic::Level::Error, L"cannot read " + path);
			return;
		}
		if (std::find(prog_.files.begin(), prog_.files.end(), path) == prog_.files.end())
			prog_.files.push_back(path);
		LoadText(text, path, DirOf(path), depth);
	}

	void LoadText(const std::wstring& text, const std::wstring& name, const std::wstring& dir, int depth)
	{
		std::wstring saveFile = file_, saveDir = dir_;
		int saveLine = line_;
		size_t ifBase = ifs_.size();
		file_ = name;
		dir_ = dir;
		std::vector<std::wstring> lines = SplitLines(text);
		for (size_t i = 0; i < lines.size(); i++)
		{
			line_ = static_cast<int>(i) + 1;
			HandleLine(lines[i], depth);
		}
		if (ifs_.size() > ifBase)   // 파일 끝에서 열린 If 는 닫음
		{
			Diag(Diagnostic::Level::Warning, L"If without EndIf at end of file");
			ifs_.resize(ifBase);
		}
		file_ = saveFile, dir_ = saveDir, line_ = saveLine;
	}

private:
	struct IfGate
	{
		bool open;
		bool taken;
		bool parentOpen;
	};

	void Diag(Diagnostic::Level level, const std::wstring& msg)
	{
		prog_.diagnostics.push_back({level, file_, line_, msg});
	}

	void ResetSelection()
	{
		selection_.clear();
		for (int i = 0; i < prog_.deviceChannels; i++)
			selection_.push_back(i);
	}

	bool IfOpen() const { return ifs_.empty() || ifs_.back().open; }

	// "Filter 3" → "Filter"
	static std::wstring CommandName(const std::wstring& raw)
	{
		std::wstring c = Trim(raw);
		size_t sp = c.find_first_of(L" \t");
		if (sp != std::wstring::npos)
		{
			std::wstring tail = Trim(c.substr(sp));
			bool digits = !tail.empty() && std::all_of(tail.begin(), tail.end(), [](wchar_t ch) { return iswdigit(ch); });
			if (digits)
				c = c.substr(0, sp);
		}
		return c;
	}

	void HandleLine(const std::wstring& rawLine, int depth)
	{
		std::wstring line = Trim(rawLine);
		if (line.empty() || line[0] == L'#')
			return;
		size_t colon = line.find(L':');
		if (colon == std::wstring::npos)
			return;
		std::wstring cmd = CommandName(line.substr(0, colon));
		std::wstring params = line.substr(colon + 1);

		if (cmd == L"Device")
		{
			deviceOpen_ = MatchDevice(params);
			return;
		}
		if (cmd == L"If" || cmd == L"ElseIf" || cmd == L"Else" || cmd == L"EndIf")
		{
			HandleIf(cmd, params);
			return;
		}
		if (!deviceOpen_ || !IfOpen())
			return;

		if (cmd == L"Eval" || params.find(L'`') != std::wstring::npos)
		{
			std::wstring expanded, err;
			if (!expr_.ExpandInline(params, expanded, err))
			{
				Diag(Diagnostic::Level::Error, L"expression: " + err);
				return;
			}
			params = expanded;
		}
		if (cmd == L"Eval")
		{
			Value v;
			std::wstring err;
			if (!expr_.Evaluate(params, v, err))
				Diag(Diagnostic::Level::Error, L"Eval: " + err);
			return;
		}
		if (cmd == L"Stage")
		{
			std::set<std::wstring> st;
			for (auto& w : SplitWs(params))
			{
				std::wstring lw = Lower(w);
				if (lw == L"pre-mix" || lw == L"post-mix" || lw == L"capture")
					st.insert(lw);
				else
					Diag(Diagnostic::Level::Error, L"unknown stage " + w);
			}
			stages_ = st;
			return;
		}
		if (cmd == L"Include")
		{
			std::wstring path = ResolvePath(dir_, params);
			LoadFile(path, depth + 1);
			return;
		}
		if (!stages_.count(ctx_.stage))
			return;

		if (cmd == L"Channel")
			HandleChannel(params);
		else if (cmd == L"NewChannel")
			HandleNewChannel(params);
		else if (cmd == L"Preamp")
			HandlePreamp(params);
		else if (cmd == L"Filter")
			HandleFilter(params);
		else if (cmd == L"Delay")
			HandleDelay(params);
		else if (cmd == L"Copy")
			HandleCopy(params);
		else if (cmd == L"GraphicEQ")
			HandleGraphicEq(params);
		else if (cmd == L"Convolution")
		{
			Op op = MakeOp(Op::Kind::Convolution, cmd, params);
			if (!SetIrFile(op, params))
				return;
			Push(op);
		}
		else if (cmd == L"MultiConvolution")
			HandleMultiConvolution(params);
		else if (cmd == L"VSTPlugin")
			HandleVst(params);
		else if (cmd == L"LoudnessCorrection")
			HandleLoudness(params);
		else if (cmd == L"VitalDSP")
			HandleVital(params);
		else if (cmd == L"DeEsser")
			HandleDeEsser(params);
		else if (cmd == L"Tube")
		{
			Op op = MakeOp(Op::Kind::Tube, cmd, params);
			if (ReadNumbers(op, {{L"warm", &op.tube.warm}, {L"clear", &op.tube.clear}}))
				Push(op);
		}
		else if (cmd == L"BassHarmonics")
		{
			Op op = MakeOp(Op::Kind::BassHarmonics, cmd, params);
			if (ReadNumbers(op, {{L"freq", &op.bassHarmonics.freq}, {L"amount", &op.bassHarmonics.amount}, {L"original", &op.bassHarmonics.original}}))
				Push(op);
		}
		else if (cmd == L"KeyShift")
			HandleKeyShift(params);
		else if (cmd == L"LevelMatch")
			prog_.levelMatch = Lower(Trim(params)) == L"on";
		else if (cmd == L"Dither")
			HandleDither(params);
		else if (cmd == L"Limiter")
			HandleLimiter(params);
		else if (cmd == L"StemSplit")
			HandleStemSplit(params);
		else if (cmd == L"Hilbert" || cmd == L"Velvet" || cmd == L"SubwooferRouting" || cmd == L"Send")
		{
			Op op = MakeOp(Op::Kind::Unsupported, cmd, params);
			Push(op);
		}
		// 나머지는 모르는 명령 → 조용히 무시 (Notes:, Equaliser: 같은 머리줄)
	}

	Op MakeOp(Op::Kind kind, const std::wstring& cmd, const std::wstring& params)
	{
		Op op;
		op.kind = kind;
		op.channels = selection_;
		op.command = cmd;
		op.params = Trim(params);
		op.source = file_;
		op.line = line_;
		return op;
	}

	void Push(Op& op) { prog_.ops.push_back(std::move(op)); }

	bool MatchDevice(const std::wstring& params)
	{
		std::wstring withGuid = Lower(deviceString_);
		std::wstring noGuid = Lower(ctx_.connectionName + L" " + ctx_.deviceName);
		for (auto& pattern : Split(params, L';'))
		{
			std::vector<std::wstring> words = SplitWs(pattern);
			if (words.empty())
				continue;
			if (words.size() == 1 && Lower(words[0]) == L"all")
				return true;
			bool all = true;
			for (auto& w : words)
			{
				std::wstring lw = Lower(w);
				const std::wstring& hay = lw.find(L'{') == std::wstring::npos ? noGuid : withGuid;
				if (hay.find(lw) == std::wstring::npos)
				{
					all = false;
					break;
				}
			}
			if (all)
				return true;
		}
		return false;
	}

	void HandleIf(const std::wstring& cmd, const std::wstring& params)
	{
		bool parentOpen = deviceOpen_ && IfOpen();
		auto eval = [&](bool active) -> bool {
			if (!active)
				return false;
			Value v;
			std::wstring err;
			if (!expr_.Evaluate(params, v, err))
			{
				Diag(Diagnostic::Level::Error, cmd + L": " + err);
				return false;
			}
			return v.Truthy();
		};
		if (cmd == L"If")
		{
			bool r = eval(parentOpen);
			ifs_.push_back({parentOpen && r, r, parentOpen});
			return;
		}
		if (ifs_.empty())
		{
			Diag(Diagnostic::Level::Error, cmd + L" without If");
			return;
		}
		IfGate& g = ifs_.back();
		if (cmd == L"EndIf")
		{
			ifs_.pop_back();
			return;
		}
		if (g.taken)
		{
			g.open = false;
			return;
		}
		bool r = cmd == L"Else" ? g.parentOpen : eval(g.parentOpen);
		g.open = g.parentOpen && r;
		g.taken = r;
	}

	// 채널 하나 찾기 (이름·번호·별칭). 없으면 -1
	int FindChannel(const std::wstring& token) const
	{
		std::wstring t = Upper(Trim(token));
		auto find = [&](const std::wstring& n) -> int {
			for (size_t i = 0; i < prog_.channelNames.size(); i++)
				if (prog_.channelNames[i] == n)
					return static_cast<int>(i);
			return -1;
		};
		int i = find(t);   // 이름이 먼저 (숫자 이름의 가상 채널 "3" 포함)
		if (i >= 0)
			return i;
		double num;
		if (ParseNumber(t, num) && num == std::floor(num))
		{
			int idx = static_cast<int>(num) - 1;
			return (idx >= 0 && idx < static_cast<int>(prog_.channelNames.size())) ? idx : -1;
		}
		if (t == L"SL")
			return find(L"RL");
		if (t == L"SR")
			return find(L"RR");
		if (t == L"RL")
			return find(L"SL");
		if (t == L"RR")
			return find(L"SR");
		if (t == L"SUB")
			return find(L"LFE");
		return -1;
	}

	void HandleChannel(const std::wstring& params)
	{
		std::vector<int> sel;
		for (auto& w : SplitWs(params))
		{
			if (Lower(w) == L"all")
			{
				for (int i = 0; i < prog_.deviceChannels; i++)
					sel.push_back(i);
				continue;
			}
			int c = FindChannel(w);
			if (c < 0)
			{
				Diag(Diagnostic::Level::Warning, L"unknown channel " + w);
				continue;
			}
			if (std::find(sel.begin(), sel.end(), c) == sel.end())
				sel.push_back(c);
		}
		selection_ = sel;
	}

	int AddVirtual(const std::wstring& name)
	{
		prog_.channelNames.push_back(Upper(name));
		return static_cast<int>(prog_.channelNames.size()) - 1;
	}

	void HandleNewChannel(const std::wstring& params)
	{
		std::wstring p = params;
		std::replace(p.begin(), p.end(), L',', L' ');
		std::vector<std::wstring> names = SplitWs(p);
		for (auto& n : names)
		{
			std::wstring u = Upper(n);
			bool bad = u.empty() || iswdigit(u[0]) || u == L"ALL" || u.find_first_of(L"=*+-.`") != std::wstring::npos;
			int existing = FindChannel(u);
			if (!bad && existing >= 0 && existing < prog_.deviceChannels)
				bad = true;
			if (bad)
			{
				Diag(Diagnostic::Level::Error, L"invalid virtual channel name " + n);
				return;
			}
		}
		for (auto& n : names)
		{
			int idx = FindChannel(n);
			if (idx < 0)
				idx = AddVirtual(n);
			if (std::find(selection_.begin(), selection_.end(), idx) == selection_.end())
				selection_.push_back(idx);
		}
	}

	// "State 1 ReferenceLevel 80 ReferenceOffset -12 Attenuation 1" (이름 값 …, 순서 자유)
	// 앱이 쓰는 줄: ReferenceLevel = 기준 음압 (늘 40 이상), ReferenceOffset = 그때의 Windows 볼륨.
	// EqualizerAPO 에서 온 줄: ReferenceLevel = 청취 위치가 75 dB 가 되는 Windows 볼륨 (40 미만) → 그 뜻으로 읽음.
	void HandleLoudness(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::Loudness, L"LoudnessCorrection", params);
		std::vector<std::wstring> w = SplitWs(params);
		bool hasLevel = false;
		for (size_t i = 0; i + 1 < w.size(); i += 2)
		{
			double v;
			if (!ParseNumber(w[i + 1], v))
			{
				Diag(Diagnostic::Level::Error, L"LoudnessCorrection: number expected after " + w[i]);
				return;
			}
			std::wstring k = Lower(w[i]);
			if (k == L"state")
			{
				if (v == 0)
					return;
			}
			else if (k == L"referencelevel")
			{
				op.loudPhon = v;
				hasLevel = true;
			}
			else if (k == L"referenceoffset")
				op.loudDb = v;
			else if (k == L"attenuation")
				op.loudAmount = v;
			else
				Diag(Diagnostic::Level::Warning, L"LoudnessCorrection: unknown parameter " + w[i]);
		}
		if (hasLevel && op.loudPhon < 40)
		{
			if (op.loudDb != 0)
				Diag(Diagnostic::Level::Warning, L"LoudnessCorrection: ReferenceOffset is added to ReferenceLevel (may differ from EqualizerAPO)");
			op.loudDb += op.loudPhon;
			op.loudPhon = 75;
		}
		Push(op);
	}

	// "Process 40 Bass -12 …" (이름 값 …, 순서 자유, 빠진 것은 기본값)
	void HandleVital(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::Vital, L"VitalDSP", params);
		VitalParams& p = op.vital;
		const std::pair<const wchar_t*, double*> keys[] = {{L"process", &p.process}, {L"bass", &p.bass}, {L"basson", &p.bassOn},
			{L"basscomp", &p.bassComp}, {L"midhi", &p.midHi}, {L"midhion", &p.midHiOn}, {L"lcfreq", &p.lcFreq}, {L"lcgain", &p.lcGain},
			{L"expander", &p.expander}, {L"harmonics", &p.harmonics}, {L"drive", &p.drive}, {L"split", &p.split},
			{L"soft", &p.soft}, {L"gain", &p.gainDb}};
		std::vector<std::wstring> w = SplitWs(params);
		for (size_t i = 0; i + 1 < w.size(); i += 2)
		{
			double v;
			if (!ParseNumber(w[i + 1], v) || !std::isfinite(v))
			{
				Diag(Diagnostic::Level::Error, L"VitalDSP: number expected after " + w[i]);
				return;
			}
			const std::wstring k = Lower(w[i]);
			auto it = std::find_if(std::begin(keys), std::end(keys), [&](auto& e) { return k == e.first; });
			if (it == std::end(keys))
				Diag(Diagnostic::Level::Warning, L"VitalDSP: unknown parameter " + w[i]);
			else
				*it->second = v;
		}
		Push(op);
	}

	// "Amount 50 Freq 7000" (%, Hz)
	void HandleDeEsser(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::DeEsser, L"DeEsser", params);
		std::vector<std::wstring> w = SplitWs(params);
		for (size_t i = 0; i + 1 < w.size(); i += 2)
		{
			double v;
			if (!ParseNumber(w[i + 1], v) || !std::isfinite(v))
			{
				Diag(Diagnostic::Level::Error, L"DeEsser: number expected after " + w[i]);
				return;
			}
			const std::wstring k = Lower(w[i]);
			if (k == L"amount")
				op.deEsser.amount = v;
			else if (k == L"freq")
				op.deEsser.freq = v;
			else
				Diag(Diagnostic::Level::Warning, L"DeEsser: unknown parameter " + w[i]);
		}
		Push(op);
	}

	// "이름 숫자 이름 숫자 …". 숫자가 아니면 오류로 적고 false
	bool ReadNumbers(const Op& op, const std::vector<std::pair<std::wstring, double*>>& to)
	{
		const std::vector<std::wstring> w = SplitWs(op.params);
		for (size_t i = 0; i + 1 < w.size(); i += 2)
		{
			double v;
			if (!ParseNumber(w[i + 1], v) || !std::isfinite(v))
			{
				Diag(Diagnostic::Level::Error, op.command + L": number expected after " + w[i]);
				return false;
			}
			const auto it = std::find_if(to.begin(), to.end(), [&](const auto& t) { return t.first == Lower(w[i]); });
			if (it == to.end())
				Diag(Diagnostic::Level::Warning, op.command + L": unknown parameter " + w[i]);
			else
				*it->second = v;
		}
		return true;
	}

	// "Semitones -2" (-12 ~ 12, 0 = 같은 만큼 늦추기만)
	void HandleKeyShift(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::KeyShift, L"KeyShift", params);
		std::vector<std::wstring> w = SplitWs(params);
		if (w.size() < 2 || Lower(w[0]) != L"semitones" || !ParseNumber(w[1], op.semitones) || !(std::fabs(op.semitones) <= KeyShift::kMaxSemitones))
		{
			Diag(Diagnostic::Level::Error, L"KeyShift: expected Semitones -12..12");
			return;
		}
		Push(op);
	}

	// "Delay 600 [Auto]" (ms, Auto = 듣는 중에 길이가 바뀌면 조용할 때까지 기다렸다 바꿈).
	// 스템을 가상 채널 DRUM · BASS · OTHER · VOC · GTR · PNO + L/R 로 내놓음 (뒤 둘은 여섯 갈래 모델일 때만 소리가 있음).
	// 장치 채널은 들어온 원음(늦춘 것)으로 덮으므로 다른 처리보다 앞에 있어야 함. 같은 가상 채널을 쓰는 두 번째 줄이 이김.
	void HandleStemSplit(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::StemSplit, L"StemSplit", params);
		std::vector<std::wstring> w = SplitWs(params);
		double v = 0;
		if (w.size() < 2 || Lower(w[0]) != L"delay" || !ParseNumber(w[1], v) || !(v >= 100 && v <= 6500))
		{
			Diag(Diagnostic::Level::Error, L"StemSplit: expected Delay 100-6500 (ms)");
			return;
		}
		op.stemDelayMs = v;
		op.stemAuto = w.size() > 2 && Lower(w[2]) == L"auto";
		for (const Op& o : prog_.ops)
			if (o.kind != Op::Kind::StemSplit && std::any_of(o.channels.begin(), o.channels.end(),
					[&](int c) { return c < prog_.deviceChannels; }) && std::none_of(prog_.ops.begin(), prog_.ops.end(),
					[](const Op& q) { return q.kind == Op::Kind::StemSplit; }))
			{
				Diag(Diagnostic::Level::Warning, L"StemSplit: processing before this line is ignored");
				break;
			}
		op.channels.clear();
		for (const wchar_t* n : {L"DRUML", L"DRUMR", L"BASSL", L"BASSR", L"OTHERL", L"OTHERR", L"VOCL", L"VOCR",
				L"GTRL", L"GTRR", L"PNOL", L"PNOR"})
		{
			const int c = FindChannel(n);
			op.channels.push_back(c >= 0 ? c : AddVirtual(n));
		}
		Push(op);
	}

	// "Ceiling -0.1" (dB, -20 ~ 0) — 디더 바로 앞에
	void HandleLimiter(const std::wstring& params)
	{
		std::vector<std::wstring> w = SplitWs(params);
		double v = 0;
		if (w.size() < 2 || Lower(w[0]) != L"ceiling" || !ParseNumber(w[1], v) || !(v >= -20 && v <= 0))
		{
			Diag(Diagnostic::Level::Error, L"Limiter: expected Ceiling -20..0 (dB)");
			return;
		}
		Op op = MakeOp(Op::Kind::Limiter, L"Limiter", params);
		op.ceilingDb = v;
		Push(op);
	}

	// "Bits 16 [HighPass]" — 마지막에 둠. 다른 문법이면 처리 안 함(통과)으로 알림
	void HandleDither(const std::wstring& params)
	{
		std::vector<std::wstring> w = SplitWs(params);
		double v = 0;
		if (w.size() >= 2 && Lower(w[0]) == L"bits" && ParseNumber(w[1], v) && v >= 8 && v <= 24)
		{
			Op op = MakeOp(Op::Kind::Dither, L"Dither", params);
			op.ditherBits = static_cast<int>(v);
			op.ditherHighPass = w.size() >= 3 && Lower(w[2]) == L"highpass";
			Push(op);
			return;
		}
		Op op = MakeOp(Op::Kind::Unsupported, L"Dither", params);
		Push(op);
	}

	void HandlePreamp(const std::wstring& params)
	{
		std::wstring p = Trim(params);
		size_t pos = 0;
		double v;
		if (!ReadNumber(p, pos, v))
		{
			Diag(Diagnostic::Level::Error, L"Preamp: number expected");
			return;
		}
		std::wstring unit = Lower(Trim(p.substr(pos)));
		if (!unit.empty() && unit != L"db")
		{
			Diag(Diagnostic::Level::Error, L"Preamp: unit must be dB");
			return;
		}
		Op op = MakeOp(Op::Kind::Gain, L"Preamp", params);
		op.gainDb = v;
		Push(op);
	}

	void HandleFilter(const std::wstring& params)
	{
		BiquadSpec spec;
		bool off = false, iir = false;
		std::vector<double> b, a;
		std::wstring err;
		if (!ParseFilterLine(params, spec, off, iir, b, a, err))
		{
			Diag(Diagnostic::Level::Error, L"Filter: " + err);
			return;
		}
		if (off)
			return;
		Op op = MakeOp(iir ? Op::Kind::Iir : Op::Kind::Biquad, L"Filter", params);
		op.spec = spec;
		op.b = b;
		op.a = a;
		Push(op);
	}

	void HandleDelay(const std::wstring& params)
	{
		std::wstring p = Trim(params);
		size_t pos = 0;
		double v;
		if (!ReadNumber(p, pos, v))
		{
			Diag(Diagnostic::Level::Error, L"Delay: number expected");
			return;
		}
		std::wstring unit = Lower(Trim(p.substr(pos)));
		double samples;
		if (unit == L"ms")
			samples = ctx_.sampleRate * v / 1000.0;
		else if (unit == L"samples" || unit == L"sample")
			samples = v;
		else
		{
			Diag(Diagnostic::Level::Error, L"Delay: unit must be ms or samples");
			return;
		}
		samples = std::floor(samples + 0.5);
		if (!(samples >= 1.0))
			samples = 1.0;
		if (samples > 32.0 * 1024 * 1024)
			samples = 32.0 * 1024 * 1024;
		Op op = MakeOp(Op::Kind::Delay, L"Delay", params);
		op.delay = samples;
		Push(op);
	}

	// "-6dB" → 선형
	static bool ParseFactor(const std::wstring& s, double& out)
	{
		std::wstring t = Trim(s);
		if (EndsWith(Lower(t), L"db"))
		{
			double db;
			if (!ParseNumber(t.substr(0, t.size() - 2), db))
				return false;
			out = std::pow(10.0, db / 20.0);
			return true;
		}
		return ParseNumber(t, out);
	}

	// 합 식을 '+' 로 나눔 (지수 표기 1e+3 의 + 는 제외)
	static std::vector<std::wstring> SplitTerms(const std::wstring& s)
	{
		std::vector<std::wstring> out;
		std::wstring cur;
		for (size_t i = 0; i < s.size(); i++)
		{
			wchar_t c = s[i];
			bool exponent = c == L'+' && i >= 2 && (s[i - 1] == L'e' || s[i - 1] == L'E') && iswdigit(s[i - 2]);
			if (c == L'+' && !exponent)
			{
				out.push_back(cur);
				cur.clear();
			}
			else
				cur += c;
		}
		out.push_back(cur);
		return out;
	}

	bool ParseTerm(const std::wstring& termIn, CopyTerm& term, std::wstring& err)
	{
		std::wstring t = Trim(termIn);
		if (t.empty())
		{
			err = L"empty term";
			return false;
		}
		size_t star = t.find(L'*');
		if (star != std::wstring::npos)
		{
			double f;
			if (!ParseFactor(t.substr(0, star), f))
			{
				err = L"bad factor " + t.substr(0, star);
				return false;
			}
			int src = FindChannel(t.substr(star + 1));
			if (src < 0)
			{
				err = L"unknown channel " + t.substr(star + 1);
				return false;
			}
			term = {src, f};
			return true;
		}
		double v;
		if (ParseNumber(t, v))
		{
			bool isConst = t.find(L'.') != std::wstring::npos || v == 0 || t.find_first_of(L"eE") != std::wstring::npos;
			if (isConst)
			{
				term = {-1, v};
				return true;
			}
			int src = FindChannel(t);
			if (src < 0)
			{
				err = L"unknown channel " + t;
				return false;
			}
			term = {src, 1.0};
			return true;
		}
		double sign = 1.0;
		std::wstring name = t;
		if (name[0] == L'-')
			sign = -1.0, name = name.substr(1);
		int src = FindChannel(name);
		if (src < 0)
		{
			err = L"unknown channel " + name;
			return false;
		}
		term = {src, sign};
		return true;
	}

	void HandleCopy(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::Copy, L"Copy", params);
		// 대상 이름 먼저 만들어 둠 (같은 줄에서 새 가상 채널을 읽지는 않음 — 줄 앞 시점의 신호)
		std::vector<std::pair<std::wstring, std::wstring>> parts;
		for (auto& a : SplitWs(params))
		{
			size_t eq = a.find(L'=');
			if (eq == std::wstring::npos || eq == 0)
			{
				Diag(Diagnostic::Level::Error, L"Copy: expected target=source in " + a);
				return;
			}
			parts.push_back({a.substr(0, eq), a.substr(eq + 1)});
		}
		// 원본 채널 해석은 새 가상 채널을 만들기 전 이름표로
		for (auto& pr : parts)
		{
			CopyAssign as;
			for (auto& t : SplitTerms(pr.second))
			{
				CopyTerm term;
				std::wstring err;
				if (!ParseTerm(t, term, err))
				{
					Diag(Diagnostic::Level::Error, L"Copy: " + err);
					return;
				}
				as.terms.push_back(term);
			}
			op.copies.push_back(as);
		}
		for (size_t i = 0; i < parts.size(); i++)
		{
			int target = FindChannel(parts[i].first);
			if (target < 0)
			{
				std::wstring u = Upper(Trim(parts[i].first));
				double n;
				bool badNumber = ParseNumber(u, n) && (n != std::floor(n) || n < 1);
				if (u.empty() || badNumber || u.find_first_of(L"*+`") != std::wstring::npos)
				{
					Diag(Diagnostic::Level::Error, L"Copy: bad target " + parts[i].first);
					return;
				}
				target = AddVirtual(u);
			}
			op.copies[i].target = target;
		}
		Push(op);
	}

	bool SetIrFile(Op& op, const std::wstring& name)
	{
		if (Trim(name).empty())
		{
			Diag(Diagnostic::Level::Error, op.command + L": no file name");
			return false;
		}
		op.file = ResolvePath(dir_, Trim(name));
		if (IsNetworkPath(op.file))
		{
			Diag(Diagnostic::Level::Error, L"network paths are not opened: " + op.file);
			return false;
		}
		if (std::find(prog_.files.begin(), prog_.files.end(), op.file) == prog_.files.end())
			prog_.files.push_back(op.file);   // 바뀌면 다시 읽음
		return true;
	}

	// MultiConvolution: L=0+1 R=0.5*2+-6dB*3 file.wav   |   MultiConvolution: L file.wav (파일의 모든 채널)
	// 각 대상 채널은 줄 앞 시점의 자기 신호에 (파일 채널 IR × 계수)의 합을 컨볼루션한 결과가 됨.
	void HandleMultiConvolution(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::MultiConvolution, L"MultiConvolution", params);
		op.channels.clear();
		std::wstring s = Trim(params);
		// '=' / '+' 둘레 공백 없애기 (파일 이름 부분은 건드리지 않게 앞에서부터 매핑만 읽음)
		std::vector<std::pair<std::wstring, std::wstring>> maps;
		size_t i = 0;
		auto skipWs = [&] {
			while (i < s.size() && iswspace(s[i]))
				i++;
		};
		while (true)
		{
			skipWs();
			size_t save = i;
			size_t nameStart = i;
			while (i < s.size() && !iswspace(s[i]) && s[i] != L'=' && s[i] != L'"')
				i++;
			std::wstring name = s.substr(nameStart, i - nameStart);
			skipWs();
			if (name.empty() || i >= s.size() || s[i] != L'=')
			{
				i = save;
				break;
			}
			i++;   // '='
			std::wstring rhs;
			while (true)
			{
				skipWs();
				size_t t0 = i;
				while (i < s.size() && !iswspace(s[i]) && s[i] != L'+')
				{
					// 계수 안의 지수 'e+' 는 이어서
					if (s[i] == L'e' || s[i] == L'E')
					{
						if (i + 1 < s.size() && s[i + 1] == L'+' && i > t0 && iswdigit(s[i - 1]))
							i++;
					}
					i++;
				}
				rhs += s.substr(t0, i - t0);
				size_t look = i;
				while (look < s.size() && iswspace(s[look]))
					look++;
				if (look < s.size() && s[look] == L'+')
				{
					rhs += L'+';
					i = look + 1;
					continue;
				}
				break;
			}
			maps.push_back({name, rhs});
		}
		std::wstring file = Trim(s.substr(i));
		if (maps.empty())
		{
			// 한 토큰 형식: 채널 + 파일
			size_t sp = 0;
			while (sp < s.size() && !iswspace(s[sp]))
				sp++;
			std::wstring ch = s.substr(0, sp);
			file = Trim(s.substr(sp));
			if (ch.empty() || file.empty())
			{
				Diag(Diagnostic::Level::Error, L"MultiConvolution: expected <channel>=<file channels> ... <file>");
				return;
			}
			maps.push_back({ch, L"*"});
		}
		if (!SetIrFile(op, file))
			return;
		for (auto& m : maps)
		{
			CopyAssign as;
			if (m.second == L"*")
				as.terms.push_back({-2, 1.0});   // 파일의 모든 채널
			else
				for (auto& t : SplitTerms(m.second))
				{
					std::wstring term = Trim(t);
					double factor = 1.0, idx;
					size_t star = term.find(L'*');
					if (star != std::wstring::npos)
					{
						if (!ParseFactor(term.substr(0, star), factor))
						{
							Diag(Diagnostic::Level::Error, L"MultiConvolution: bad factor " + term.substr(0, star));
							return;
						}
						term = Trim(term.substr(star + 1));
					}
					if (!ParseNumber(term, idx) || idx < 0 || idx != std::floor(idx))
					{
						Diag(Diagnostic::Level::Error, L"MultiConvolution: bad file channel " + term);
						return;
					}
					as.terms.push_back({static_cast<int>(idx), factor});
				}
			int target = FindChannel(m.first);
			if (target < 0)
			{
				std::wstring u = Upper(Trim(m.first));
				if (u.empty() || u.find_first_of(L"*+`=") != std::wstring::npos)
				{
					Diag(Diagnostic::Level::Error, L"MultiConvolution: bad channel " + m.first);
					return;
				}
				target = AddVirtual(u);
			}
			as.target = target;
			op.copies.push_back(as);
		}
		Push(op);
	}


	// 따옴표를 지키며 공백으로 나눔
	static std::vector<std::wstring> Tokens(const std::wstring& s)
	{
		std::vector<std::wstring> out;
		size_t i = 0;
		while (i < s.size())
		{
			while (i < s.size() && iswspace(s[i]))
				i++;
			if (i >= s.size())
				break;
			std::wstring t;
			if (s[i] == L'"')
			{
				size_t e = s.find(L'"', i + 1);
				if (e == std::wstring::npos)
					e = s.size();
				t = s.substr(i + 1, e - i - 1);
				i = e + 1;
			}
			else
			{
				size_t e = i;
				while (e < s.size() && !iswspace(s[e]))
					e++;
				t = s.substr(i, e - i);
				i = e;
			}
			out.push_back(t);
		}
		return out;
	}

	// VSTPlugin: Library "<path>" [ChunkData "<b64>" | <param> <value> ...] [Input <l> Output <l>]
	//            [InputChannels a,b] [OutputChannels a,-,b] [StereoInput 1]
	void HandleVst(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::Vst, L"VSTPlugin", params);
		std::vector<std::wstring> t = Tokens(params);
		std::wstring lib, inL, outL, inFill, outFill;
		for (size_t i = 0; i < t.size(); i++)
		{
			const std::wstring& k = t[i];
			bool hasValue = i + 1 < t.size();
			if (k == L"Library" && hasValue)
				lib = t[++i];
			else if (k == L"ChunkData" && hasValue)
				op.vstChunk = t[++i];
			else if (k == L"Input" && hasValue)
				inL = t[++i];
			else if (k == L"Output" && hasValue)
				outL = t[++i];
			else if (k == L"InputChannels" && hasValue)
				inFill = t[++i];
			else if (k == L"OutputChannels" && hasValue)
				outFill = t[++i];
			else if (k == L"StereoInput" && hasValue)
				op.vstStereoInput = t[++i] == L"1";
			else if (hasValue)
			{
				double v;
				if (!ParseNumber(t[i + 1], v))
				{
					Diag(Diagnostic::Level::Error, L"VSTPlugin: value expected after " + k);
					return;
				}
				op.vstParams.push_back({k, v});
				i++;
			}
			else
			{
				Diag(Diagnostic::Level::Error, L"VSTPlugin: dangling " + k);
				return;
			}
		}
		if (lib.empty())
		{
			Diag(Diagnostic::Level::Error, L"VSTPlugin: Library \"<path>\" is required");
			return;
		}
		if (!op.vstChunk.empty() && !op.vstParams.empty())
		{
			Diag(Diagnostic::Level::Error, L"VSTPlugin: use either ChunkData or parameters, not both");
			return;
		}
		if (inL.empty() != outL.empty())
		{
			Diag(Diagnostic::Level::Error, L"VSTPlugin: Input and Output must be given together");
			return;
		}
		auto layout = [&](const std::wstring& n, int& out) {
			if (n.empty())
				return true;
			static const struct
			{
				const wchar_t* name;
				int ch;
			} tab[] = {{L"Auto", -1}, {L"Mono", 1}, {L"Stereo", 2}, {L"4.0", 4}, {L"4.1", 5}, {L"5.0", 5}, {L"5.1", 6},
				{L"6.1", 7}, {L"7.1", 8}, {L"7.1.2", 10}, {L"7.1.4", 12}, {L"13.1", 14}};
			for (auto& x : tab)
				if (_wcsicmp(n.c_str(), x.name) == 0)
				{
					out = x.ch;
					return true;
				}
			Diag(Diagnostic::Level::Error, L"VSTPlugin: unknown layout " + n);
			return false;
		};
		if (!layout(inL, op.vstIn) || !layout(outL, op.vstOut))
			return;
		if (op.vstStereoInput && op.vstIn != 0)
		{
			Diag(Diagnostic::Level::Error, L"VSTPlugin: StereoInput cannot be combined with Input/Output");
			return;
		}
		// 채우기 목록: 이름은 지금 있는 모든 채널, 번호는 지금 선택 안에서
		auto fill = [&](const std::wstring& list, int layoutCh, std::vector<int>& out, const wchar_t* what) {
			if (list.empty())
				return true;
			if (layoutCh <= 0)
			{
				Diag(Diagnostic::Level::Error, std::wstring(L"VSTPlugin: ") + what + L" needs an explicit layout");
				return false;
			}
			for (auto& e : Split(list, L','))
			{
				std::wstring n = Trim(e);
				if (n == L"-")
				{
					out.push_back(-1);
					continue;
				}
				double num;
				int ch = -1;
				if (ParseNumber(n, num) && num == std::floor(num))
				{
					int k = static_cast<int>(num);
					if (k >= 1 && k <= static_cast<int>(selection_.size()))
						ch = selection_[static_cast<size_t>(k - 1)];
				}
				else
				{
					std::wstring u = Upper(n);
					for (size_t i = 0; i < prog_.channelNames.size(); i++)
						if (prog_.channelNames[i] == u)
							ch = static_cast<int>(i);
					if (ch < 0)
						ch = FindChannel(n);
				}
				if (ch < 0)
				{
					Diag(Diagnostic::Level::Error, std::wstring(L"VSTPlugin: ") + what + L" names unknown channel " + n);
					return false;
				}
				out.push_back(ch);
			}
			if (static_cast<int>(out.size()) != layoutCh)
			{
				Diag(Diagnostic::Level::Error, std::wstring(L"VSTPlugin: ") + what + L" must list " +
					std::to_wstring(layoutCh) + L" entries");
				return false;
			}
			return true;
		};
		if (!fill(inFill, op.vstIn, op.vstInFill, L"InputChannels") || !fill(outFill, op.vstOut, op.vstOutFill, L"OutputChannels"))
			return;
		std::set<int> used;
		for (int c : op.vstOutFill)
			if (c >= 0 && !used.insert(c).second)
			{
				Diag(Diagnostic::Level::Error, L"VSTPlugin: two output slots write the same channel");
				return;
			}
		// 경로: 상대 경로는 이 설정 파일 기준
		op.file = ResolvePath(dir_, lib);
		if (IsNetworkPath(op.file))
		{
			Diag(Diagnostic::Level::Error, L"network paths are not opened: " + op.file);
			return;
		}
		Push(op);
	}

	void HandleGraphicEq(const std::wstring& params)
	{
		Op op = MakeOp(Op::Kind::GraphicEq, L"GraphicEQ", params);
		for (auto& pair : Split(params, L';'))
		{
			std::wstring t = Trim(pair);
			if (t.empty())
				continue;
			size_t pos = 0;
			double f, g;
			if (!ReadNumber(t, pos, f) || !ReadNumber(t, pos, g))
			{
				Diag(Diagnostic::Level::Error, L"GraphicEQ: expected frequency/gain pairs");
				return;
			}
			op.nodes.push_back({f, g});
		}
		if (op.nodes.empty())
		{
			Diag(Diagnostic::Level::Error, L"GraphicEQ: no bands");
			return;
		}
		Push(op);
	}

	const Context& ctx_;
	Program& prog_;
	ExprContext expr_;
	std::wstring deviceString_;
	std::set<std::wstring> stages_;
	std::vector<int> selection_;
	std::vector<IfGate> ifs_;
	bool deviceOpen_ = true;
	std::wstring file_, dir_;
	int line_ = 0;

	friend Program ddk::LoadConfig(const std::wstring&, const Context&);
	friend Program ddk::LoadConfigText(const std::wstring&, const std::wstring&, const std::wstring&, const Context&);

public:
	std::vector<std::wstring> RegistryKeys() const { return expr_.registryKeys; }
};
}  // namespace

Program LoadConfig(const std::wstring& path, const Context& ctx)
{
	Program prog;
	Loader l(ctx, prog);
	l.LoadFile(path, 0);
	prog.registryKeys = l.RegistryKeys();
	return prog;
}

Program LoadConfigText(const std::wstring& text, const std::wstring& name, const std::wstring& baseDir, const Context& ctx)
{
	Program prog;
	Loader l(ctx, prog);
	l.LoadText(text, name, baseDir, 0);
	prog.registryKeys = l.RegistryKeys();
	return prog;
}
}  // namespace ddk
