// 엔진 코어 테스트. 인자 없이 돌리면 단위 테스트, DDK_PRESET_DIR 가 있으면 사용자 프리셋 전체도 읽어 봄.
#include "../core/Config.h"
#include "../core/Convolver.h"
#include "../core/Fft.h"
#include "../core/Engine.h"
#include "../core/Expr.h"
#include "../core/Limiter.h"
#include "../core/Loudness.h"
#include "../core/Text.h"
#include "../vst/Plugin.h"
#include "../vst/PluginGuard.h"
#include "../apo/EngineHost.h"

#include <windows.h>
#include <xmmintrin.h>

#include <cmath>
#include <complex>
#include <cstdio>
#include <fstream>
#include <sstream>
#include <functional>
#include <random>
#include <memory>
#include <string>
#include <vector>

using namespace ddk;

static int g_fail = 0, g_pass = 0;

// 상태 파일 · 터진 기록이 진짜 폴더(ProgramData)에 섞이지 않게
static void OwnStatusDir()
{
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	const std::wstring dir = std::wstring(tmp) + L"ddk_test_status";
	CreateDirectoryW(dir.c_str(), nullptr);
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", dir.c_str());
}

static void Check(bool ok, const std::wstring& what)
{
	if (ok)
		g_pass++;
	else
	{
		g_fail++;
		wprintf(L"  FAIL: %s\n", what.c_str());
	}
}

static bool Near(double a, double b, double tol = 1e-9)
{
	return std::fabs(a - b) <= tol * (std::max)(1.0, std::fabs(b));
}

static Context Stereo(double fs = 48000)
{
	Context c;
	c.deviceName = L"SMSL USB DAC";
	c.connectionName = L"Speakers";
	c.deviceGuid = L"{8e8788ea-b71d-4344-bcad-eeae48a60c06}";
	c.sampleRate = fs;
	return c;
}

static Context Surround71()
{
	Context c = Stereo();
	c.inputChannels = c.outputChannels = 8;
	c.channelMask = 0x63F;   // KSAUDIO_SPEAKER_7POINT1_SURROUND
	return c;
}

static Program Load(const std::wstring& text, const Context& ctx = Stereo())
{
	return LoadConfigText(text, L"test", L".", ctx);
}

// 한 채널 임펄스를 넣고 n 샘플 결과
static std::vector<std::vector<double>> Run(const Program& p, const std::vector<std::vector<double>>& in, int n,
	double fs = 48000)
{
	Engine e;
	e.Build(p, fs, n);
	std::vector<std::vector<double>> buf = in;
	for (auto& c : buf)
		c.resize(static_cast<size_t>(n), 0.0);
	e.ProcessPlanar(buf, n);
	return buf;
}

static void TestExpr()
{
	wprintf(L"[expr]\n");
	ExprContext x;
	x.constants[L"sampleRate"] = Value::Number(48000, true);
	x.constants[L"deviceName"] = Value::String(L"High Definition Audio Device");
	Value v;
	std::wstring err;
	auto num = [&](const wchar_t* e, double expect) {
		bool ok = x.Evaluate(e, v, err) && v.type == Value::Type::Num && Near(v.num, expect, 1e-12);
		Check(ok, std::wstring(L"expr ") + e + L" = " + FormatNumber(expect) + (ok ? L"" : L" got " + v.ToString() + L" " + err));
	};
	auto boolean = [&](const wchar_t* e, bool expect) {
		bool ok = x.Evaluate(e, v, err) && v.Truthy() == expect;
		Check(ok, std::wstring(L"expr ") + e + (ok ? L"" : L" " + err));
	};
	num(L"1+2*3", 7);
	num(L"(1+2)*3", 9);
	num(L"2^3^2", 512);
	num(L"-2^2", -4);
	num(L"10/4", 2.5);
	num(L"a=3; b=a*2; b+1", 7);
	num(L"a+=2; a", 5);
	num(L"sampleRate/1000", 48);
	num(L"sin(pi/2)", 1);
	num(L"log10(1000)", 3);
	num(L"ln(e)", 1);
	num(L"min(3,1,2)+max(4,5)", 6);
	num(L"sum(1,2,3)", 6);
	num(L"sqrt(16)", 4);
	num(L"(int)3.7", 3);
	num(L"5 & 3", 1);
	num(L"1 << 4", 16);
	num(L"sizeof({1,2,3})", 3);
	num(L"{10,20,30}[1]", 20);
	num(L"strlen(\"abc\")", 3);
	num(L"str2dbl(\"2.5\")", 2.5);
	num(L"sampleRate == 48000 ? 1 : 2", 1);
	boolean(L"1 < 2 and 3 > 2", true);
	boolean(L"1 > 2 or false", false);
	boolean(L"true xor true", false);
	boolean(L"\"a\" + 1 == \"a1\"", true);
	boolean(L"sizeof(regexSearch(\"High Definition .*\", deviceName)) > 0", true);
	boolean(L"regexReplace(\"a+\", \"caaat\", \"o\") == \"cot\"", true);
	boolean(L"toupper(\"ab\") == \"AB\"", true);
	Check(!x.Evaluate(L"1 +", v, err), L"syntax error is reported");
	Check(!x.Evaluate(L"unknownVar + 1", v, err), L"unknown variable is reported");
	Check(!x.Evaluate(L"sampleRate = 1", v, err), L"constants cannot be assigned");

	std::wstring out;
	x.Evaluate(L"g=0.5", v, err);
	Check(x.ExpandInline(L"Gain `20*log10(g)` dB", out, err) && StartsWith(out, L"Gain -6.0205"), L"inline expression: " + out);
	Check(x.ExpandInline(L"Fc `fs=48000; fs/2` Hz", out, err) && out == L"Fc 24000 Hz", L"inline integer: " + out);
}

static void TestBiquad()
{
	wprintf(L"[biquad]\n");
	struct Case
	{
		const wchar_t* line;
		double fs;
		double c[5];
	} cases[] = {
		{L"ON PK Fc 1000 Hz Gain -6 dB Q 1.41", 48000,
			{0.96938872935163245, -1.8612032342275215, 0.90787475421569108, -1.8612032342275215, 0.87726348356732353}},
		{L"ON LSC Fc 105 Hz Gain 5.5 dB Q 0.7", 44100,
			{1.0034022115531656, -1.9816898760832049, 0.97859204473287731, -1.9817612708272148, 0.9819228615420329}},
		{L"ON HSC Fc 8000 Hz Gain -6 dB Q 0.71", 48000,
			{0.6361613023020336, -0.27622981633889276, 0.13165177662206443, -0.79577809077202055, 0.28736135335722596}},
		{L"ON PK Fc 15000 Hz Gain 3 dB Q 2", 96000,
			{1.0614114674210213, -0.9457330566536073, 0.64086306142372151, -0.9457330566536073, 0.70227452884474273}},
	};
	for (auto& t : cases)
	{
		BiquadSpec s;
		bool off, iir;
		std::vector<double> b, a;
		std::wstring err;
		bool ok = ParseFilterLine(t.line, s, off, iir, b, a, err);
		BiquadCoeffs c = DesignBiquad(s, t.fs);
		ok = ok && Near(c.b0, t.c[0], 1e-12) && Near(c.b1, t.c[1], 1e-12) && Near(c.b2, t.c[2], 1e-12) &&
			Near(c.a1, t.c[3], 1e-12) && Near(c.a2, t.c[4], 1e-12);
		Check(ok, std::wstring(L"same coefficients as the app (filters.py): ") + t.line);
	}

	auto parse = [](const wchar_t* line, BiquadSpec& s) {
		bool off, iir;
		std::vector<double> b, a;
		std::wstring err;
		return ParseFilterLine(line, s, off, iir, b, a, err);
	};
	BiquadSpec s;
	// 응답 확인
	Check(parse(L"ON PK Fc 1000 Hz Gain -6 dB Q 1.41", s) && Near(BiquadResponseDb(DesignBiquad(s, 48000), 1000, 48000), -6, 1e-9),
		L"PK gain at Fc");
	Check(parse(L"ON LP Fc 1000 Hz", s) && Near(s.width, 0.70710678118654752) &&
			Near(BiquadResponseDb(DesignBiquad(s, 48000), 1000, 48000), -3.0103, 1e-4),
		L"LP default Q -3 dB at Fc");
	Check(parse(L"ON NO Fc 800 Hz", s) && Near(s.width, 30) && BiquadResponseDb(DesignBiquad(s, 48000), 800, 48000) < -100,
		L"notch default Q 30");
	Check(parse(L"ON LS Fc 300 Hz Gain 5.0 dB", s) && s.widthKind == WidthKind::Slope && Near(s.width, 0.9) && !s.cornerFreq,
		L"LS default S 0.9 centre frequency");
	Check(parse(L"ON LSC 10.8 dB Fc 300 Hz Gain 5.0 dB", s) && s.widthKind == WidthKind::Slope && Near(s.width, 0.9) &&
			!s.cornerFreq,
		L"LSC slope 10.8 dB = S 0.9");
	Check(parse(L"ON LS 6dB Fc 50.0 Hz Gain 7.2 dB", s) && Near(s.width, 0.5) && s.cornerFreq, L"LS 6dB corner frequency");
	Check(parse(L"ON HS 12dB Fc 500 Hz Gain 5 dB", s) && Near(s.width, 1.0) && s.cornerFreq, L"HS 12dB corner");
	Check(parse(L"ON HSC Fc 100 Hz Gain -6.0 dB Q 0.4272", s) && s.widthKind == WidthKind::Q && !s.cornerFreq, L"HSC with Q");
	{
		// 모서리 주파수 셸프: 모서리에서 최대 이득보다 약 3 dB 낮음
		parse(L"ON LS 12dB Fc 1000 Hz Gain 12 dB", s);
		BiquadCoeffs c = DesignBiquad(s, 48000);
		double dc = BiquadResponseDb(c, 1, 48000), atFc = BiquadResponseDb(c, 1000, 48000);
		Check(Near(dc, 12, 1e-3) && atFc > 8.5 && atFc < 9.5, L"LS 12dB corner: " + FormatNumber(atFc) + L" dB at Fc");
	}
	Check(parse(L"ON PEQ Fc 100 Hz Gain 1.0 dB BW Oct 0.167", s) && s.widthKind == WidthKind::Bandwidth, L"PEQ bandwidth");
	Check(parse(L"ON Modal Fc 100 Hz Gain 3.0 dB Q 5.41 T60 target 100 ms", s) && Near(s.width, 5.41), L"Modal ignores T60");
	Check(parse(L"ON AP Fc 900 Hz Order 1", s) && s.order == 1, L"AP order 1");
	{
		parse(L"ON AP Fc 900 Hz Q 0.707", s);
		BiquadCoeffs c = DesignBiquad(s, 48000);
		Check(Near(BiquadResponseDb(c, 100, 48000), 0, 1e-9) && Near(BiquadResponseDb(c, 9000, 48000), 0, 1e-9), L"AP is flat");
	}
	Check(!parse(L"ON PK Fc 1000 Hz Gain 3 dB", s), L"PK without Q is an error");
	Check(!parse(L"ON XX Fc 1000 Hz", s), L"unknown type is an error");
	{
		bool off, iir;
		std::vector<double> b, a;
		std::wstring err;
		Check(ParseFilterLine(L"OFF PK Fc 1000 Hz Gain 3 dB Q 1", s, off, iir, b, a, err) && off, L"OFF line");
		Check(ParseFilterLine(L"ON IIR Order 2 Coefficients 0.0380602 0.0761205 0.0380602 1.2706 -1.84776 0.729402", s, off, iir,
				  b, a, err) &&
				iir && b.size() == 3 && a.size() == 3,
			L"IIR coefficients");
		Check(!ParseFilterLine(L"ON IIR Order 2 Coefficients 1 2 3", s, off, iir, b, a, err), L"IIR wrong count");
	}
	{
		// 나이퀴스트 넘는 필터: 접혀도 안정하면 그대로, 불안정이면 통과
		parse(L"ON PK Fc 30000 Hz Gain 3 dB Q 1", s);
		BiquadCoeffs c = DesignBiquad(s, 44100);
		Check(c.passThrough || (std::isfinite(c.b0) && std::fabs(c.a2) < 1), L"above Nyquist stays stable");
	}
}

static void TestConfig()
{
	wprintf(L"[config]\n");
	{
		Program p = Load(L"Preamp: -6 dB\nFilter 1: ON PK Fc 1000 Hz Gain -3 dB Q 1\nFilter: OFF PK Fc 1 Hz Gain 1 dB Q 1\n"
						 L"preamp: -3 dB\n# comment: x\nNotes: hello\nEqualiser: Generic\n");
		Check(p.ops.size() == 2 && p.ops[0].kind == Op::Kind::Gain && p.ops[1].kind == Op::Kind::Biquad && p.errorCount() == 0,
			L"basic lines, case-sensitive commands, unknown headers ignored");
	}
	{
		Program p = Load(L"Device: SMSL\nPreamp: -1 dB\nDevice: Realtek\nPreamp: -2 dB\nDevice: all\nPreamp: -3 dB\n"
						 L"Device: usb dac speakers\nPreamp: -4 dB\nDevice: {8e8788ea-b71d-4344-bcad-eeae48a60c06}\nPreamp: -5 dB\n"
						 L"Device: Realtek; smsl\nPreamp: -6 dB\nDevice: 8e8788ea\nPreamp: -7 dB\n");
		std::vector<double> g;
		for (auto& o : p.ops)
			g.push_back(o.gainDb);
		Check(g == std::vector<double>({-1, -3, -4, -5, -6}), L"Device matching (words, alternatives, GUID only with braces)");
	}
	{
		Program p = Load(L"If: sampleRate == 44100\nPreamp: -1 dB\nElseIf: sampleRate == 48000\nPreamp: -2 dB\n"
						 L"  If: inputChannelCount == 2\n  Preamp: -3 dB\n  Else:\n  Preamp: -4 dB\n  EndIf:\n"
						 L"Else:\nPreamp: -5 dB\nEndIf:\nPreamp: -6 dB\n");
		std::vector<double> g;
		for (auto& o : p.ops)
			g.push_back(o.gainDb);
		Check(g == std::vector<double>({-2, -3, -6}), L"If / ElseIf / Else / nested");
	}
	{
		Program p = Load(L"Eval: fc=700.0\nEval: fs=sampleRate\nFilter: ON HS 6 dB Fc `fc` Hz Gain 2 dB\n"
						 L"Filter: ON PK Fc `fs/48` Hz Gain 1 dB Q 1\n");
		Check(p.ops.size() == 2 && Near(p.ops[0].spec.fc, 700) && p.ops[0].spec.cornerFreq && Near(p.ops[1].spec.fc, 1000),
			L"Eval variables and inline expressions in Filter");
	}
	{
		Program p = Load(L"Stage: pre-mix\nPreamp: -1 dB\nStage: post-mix\nPreamp: -2 dB\n");
		Check(p.ops.size() == 1 && p.ops[0].gainDb == -2, L"Stage: only post-mix runs in post-mix");
		Context pre = Stereo();
		pre.stage = L"pre-mix";
		Program q = Load(L"Preamp: -9 dB\nStage: pre-mix\nPreamp: -1 dB\n", pre);
		Check(q.ops.size() == 1 && q.ops[0].gainDb == -1, L"Stage: default skips pre-mix");
	}
	{
		Program p = Load(L"Channel: L\nPreamp: -1 dB\nChannel: 2 L\nPreamp: -2 dB\nChannel: all\nPreamp: -3 dB\n");
		Check(p.ops[0].channels == std::vector<int>({0}) && p.ops[1].channels == std::vector<int>({1, 0}) &&
				p.ops[2].channels == std::vector<int>({0, 1}),
			L"Channel names, numbers, all");
		Program q = Load(L"Channel: SL SR RL\nPreamp: -1 dB\n", Surround71());
		Check(q.ops[0].channels == std::vector<int>({6, 7, 4}), L"7.1 channel names (SL=7, SR=8, RL=5)");
		Context five = Stereo();
		five.outputChannels = 6;
		five.channelMask = 0x3F;   // 5.1 (back)
		Program r = Load(L"Channel: SL SR SUB\nPreamp: -1 dB\n", five);
		Check(r.ops[0].channels == std::vector<int>({4, 5, 3}), L"aliases SL->RL, SR->RR, SUB->LFE");
	}
	{
		Program p = Load(L"Delay: 10 ms\nDelay: 0.2 ms\nDelay: 512 samples\nDelay: 0 ms\n");
		Check(p.ops.size() == 4 && p.ops[0].delay == 480 && p.ops[1].delay == 10 && p.ops[2].delay == 512 && p.ops[3].delay == 1,
			L"Delay rounding and minimum 1 sample");
	}
	{
		Program p = Load(L"Copy: VL=1.0*L VR=1.0*R\nCopy: L=0.5*R2 R=L+-6dB*R VC=0.5\nCopy: X=2 Y=2.0 Z=0\n");
		Check(p.errorCount() == 1, L"Copy: unknown source R2 is an error");
		Program q = Load(L"Copy: VL=1.0*L VR=R\nCopy: L=VR R=-6dB*VL C1=0.5 Z=0 X=2\n");
		const auto& c = q.ops[1].copies;
		Check(q.errorCount() == 0 && q.channelNames.size() == 7 && c[1].terms[0].source == 2 &&
				Near(c[1].terms[0].factor, std::pow(10, -6 / 20.0)) && c[2].terms[0].source == -1 &&
				Near(c[2].terms[0].factor, 0.5) && c[3].terms[0].source == -1 && c[4].terms[0].source == 1,
			L"Copy: virtual channels, dB factors, constants vs channel numbers");
	}
	{
		// SECS 내보내기: 스테레오 장치에서 숫자 이름 가상 채널 3, 4
		Program p = Load(L"Copy: 3=L 4=R\nChannel: 3\nPreamp: -1 dB\nCopy: L=L+4 R=R+3\n");
		Check(p.errorCount() == 0 && p.channelNames.size() == 4 && p.ops[1].channels == std::vector<int>({2}) &&
				p.ops[2].copies[0].terms[1].source == 3,
			L"Copy: numeric virtual channels on a stereo device");
	}
	{
		Program p = Load(L"NewChannel: VC, VRL\nPreamp: -1 dB\nNewChannel: L\n");
		Check(p.ops[0].channels == std::vector<int>({0, 1, 2, 3}) && p.errorCount() == 1,
			L"NewChannel adds to selection, device names refused");
	}
	{
		Program p = Load(L"GraphicEQ: 25 6; 40 4.5; 63 3\nConvolution: ir.wav\nVSTPlugin: Library \"x.vst3\"\n");
		Check(p.ops.size() == 3 && p.ops[0].nodes.size() == 3 && p.ops[1].kind == Op::Kind::Convolution &&
				p.ops[2].kind == Op::Kind::Vst && p.ops[2].file.find(L"x.vst3") != std::wstring::npos,
			L"GraphicEQ / Convolution / VSTPlugin parsed");
	}
	{
		// Include: 임시 폴더에 파일 둘
		wchar_t tmp[MAX_PATH];
		GetTempPathW(MAX_PATH, tmp);
		std::wstring dir = std::wstring(tmp) + L"ddk_engine_test";
		CreateDirectoryW(dir.c_str(), nullptr);
		CreateDirectoryW((dir + L"\\sub").c_str(), nullptr);
		auto write = [](const std::wstring& path, const std::string& s) {
			FILE* f = nullptr;
			_wfopen_s(&f, path.c_str(), L"wb");
			fwrite(s.data(), 1, s.size(), f);
			fclose(f);
		};
		write(dir + L"\\config.txt", "Preamp: -1 dB\nInclude: sub\\a.txt\nPreamp: -3 dB\nInclude: \"missing.txt\"\n");
		write(dir + L"\\sub\\a.txt", "\xEF\xBB\xBF# \xED\x95\x9C\xEA\xB8\x80 comment\nChannel: L\nPreamp: -2 dB\nIf: 1\nInclude: a.txt\n");
		Program p = LoadConfig(dir + L"\\config.txt", Stereo());
		bool ok = p.ops.size() >= 3 && p.ops[0].gainDb == -1 && p.ops[1].gainDb == -2;
		// 자기 자신을 포함 → 100 단계에서 멈춤, 마지막 -3 dB 는 L 에만 (Channel 은 파일을 넘어 이어짐)
		ok = ok && p.ops.back().gainDb == -3 && p.ops.back().channels == std::vector<int>({0});
		Check(ok && p.files.size() == 2 && p.errorCount() >= 2, L"Include: relative path, UTF-8 BOM, recursion limit, missing file");
	}
}

static void TestEngine()
{
	wprintf(L"[engine]\n");
	const int n = 4096;
	std::vector<double> imp(n, 0.0);
	imp[0] = 1.0;
	{
		auto out = Run(Load(L"Preamp: -6.0206 dB\n"), {imp, imp}, n);
		Check(Near(out[0][0], 0.5, 1e-5) && Near(out[1][0], 0.5, 1e-5), L"Preamp halves");
	}
	{
		auto out = Run(Load(L"Channel: R\nDelay: 10 samples\n"), {imp, imp}, n);
		Check(out[0][0] == 1.0 && out[1][0] == 0.0 && out[1][10] == 1.0, L"Delay on R only");
	}
	{
		std::vector<double> l(n, 0.25), r(n, 0.5);
		auto out = Run(Load(L"Copy: L=R R=L\nCopy: L=L+0.5*R\n"), {l, r}, 8);
		Check(Near(out[0][3], 0.5 + 0.125) && Near(out[1][3], 0.25), L"Copy swaps using values before the line");
	}
	{
		// 업믹스 프리셋 모양: 가상 채널을 거쳐 7.1 로
		std::vector<double> l(16, 1.0), r(16, 0.0);
		Program p = Load(L"Copy: VC=0.7071*L+0.7071*R\nCopy: VSL=0.866*L+-0.5*R\nCopy: C=VC SL=-1.0*VSL L=L\n", Surround71());
		std::vector<std::vector<double>> in(8, std::vector<double>(16, 0.0));
		in[0] = l;
		in[1] = r;
		auto out = Run(p, in, 16);
		Check(Near(out[2][5], 0.7071) && Near(out[6][5], -0.866) && Near(out[0][5], 1.0), L"virtual channels feed device channels");
	}
	{
		// PK 필터의 임펄스 응답을 DFT 해서 1 kHz 에서 -6 dB
		auto out = Run(Load(L"Filter: ON PK Fc 1000 Hz Gain -6 dB Q 1.41\n"), {imp, imp}, n);
		double re = 0, im = 0, w = 2 * 3.14159265358979 * 1000 / 48000;
		for (int i = 0; i < n; i++)
			re += out[0][i] * std::cos(w * i), im -= out[0][i] * std::sin(w * i);
		Check(Near(20 * std::log10(std::hypot(re, im)), -6, 1e-3), L"PK impulse response is -6 dB at Fc");
	}
	{
		// 같은 채널의 필터는 한 체인으로 이어짐 — 결과는 따로 돌린 것과 같아야 함
		auto a = Run(Load(L"Filter: ON PK Fc 100 Hz Gain 3 dB Q 1\nFilter: ON HSC Fc 8000 Hz Gain -2 dB Q 0.7\n"), {imp}, 512);
		auto b1 = Run(Load(L"Filter: ON PK Fc 100 Hz Gain 3 dB Q 1\n"), {imp}, 512);
		auto b2 = Run(Load(L"Filter: ON HSC Fc 8000 Hz Gain -2 dB Q 0.7\n"), b1, 512);
		bool same = true;
		for (int i = 0; i < 512; i++)
			same = same && Near(a[0][i], b2[0][i], 1e-12);
		Check(same, L"chained biquads equal sequential processing");
	}
	{
		// 인터리브 float, 블록이 버퍼보다 길어도 이어서 처리 (지연 줄 상태 유지)
		Engine e;
		e.Build(Load(L"Delay: 100 samples\n"), 48000, 64);
		std::vector<float> io(2 * 300, 0.0f);
		io[0] = 1.0f;
		e.Process(io.data(), 2, io.data(), 2, 300);
		Check(io[2 * 100] == 1.0f && io[0] == 0.0f, L"Process splits long blocks and keeps state");
	}
	{
		// 불안정한 IIR → NaN 차단
		Engine e;
		e.Build(Load(L"Filter: ON IIR Order 1 Coefficients 1 0 1 -2\n"), 48000, 256);
		std::vector<float> io(2 * 256, 0.5f);
		for (int k = 0; k < 20; k++)
			e.Process(io.data(), 2, io.data(), 2, 256);
		bool finite = true;
		for (float v : io)
			finite = finite && std::isfinite(v);
		Check(finite, L"output guard: no NaN/Inf reaches the device");
	}
}

// ---------- 사용자 프리셋 모음 ----------
static void Walk(const std::wstring& dir, std::vector<std::wstring>& out)
{
	WIN32_FIND_DATAW fd;
	HANDLE h = FindFirstFileW((dir + L"\\*").c_str(), &fd);
	if (h == INVALID_HANDLE_VALUE)
		return;
	do
	{
		std::wstring name = fd.cFileName;
		if (name == L"." || name == L"..")
			continue;
		std::wstring path = dir + L"\\" + name;
		if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)
			Walk(path, out);
		else if (EndsWith(Lower(name), L".txt"))
			out.push_back(path);
	} while (FindNextFileW(h, &fd));
	FindClose(h);
}

static bool LooksLikeApo(const std::wstring& path)
{
	std::wstring text;
	if (!ReadTextFile(path, text))
		return false;
	static const wchar_t* cmds[] = {L"Preamp", L"Filter", L"Convolution", L"GraphicEQ", L"Copy", L"Channel", L"Include",
		L"VSTPlugin", L"Delay", L"Device", L"Stage", L"If", L"Eval", L"LoudnessCorrection"};
	for (auto& line : SplitLines(text))
	{
		std::wstring t = Trim(line);
		size_t colon = t.find(L':');
		if (colon == std::wstring::npos)
			continue;
		std::wstring c = Trim(t.substr(0, colon));
		size_t sp = c.find(L' ');
		if (sp != std::wstring::npos)
			c = c.substr(0, sp);
		for (auto* k : cmds)
			if (c == k)
				return true;
	}
	return false;
}


// ---------- 컨볼루션 ----------
static std::wstring TempDir()
{
	wchar_t t[MAX_PATH];
	GetTempPathW(MAX_PATH, t);
	std::wstring d = std::wstring(t) + L"ddk_conv_test";
	CreateDirectoryW(d.c_str(), nullptr);
	return d;
}

// bits: 16 | 24 | 32(float) , ext: WAVE_FORMAT_EXTENSIBLE 로 씀
static void WriteWav(const std::wstring& path, const std::vector<std::vector<double>>& ch, int rate, int bits, bool ext = false)
{
	int nch = static_cast<int>(ch.size());
	size_t frames = ch[0].size();
	int bytes = bits / 8, align = bytes * nch;
	std::vector<unsigned char> d;
	auto u16 = [&](unsigned v) { d.push_back(v & 255), d.push_back((v >> 8) & 255); };
	auto u32 = [&](unsigned v) { u16(v & 0xFFFF), u16(v >> 16); };
	auto tag4 = [&](const char* t) { d.insert(d.end(), t, t + 4); };
	tag4("RIFF");
	u32(0);
	tag4("WAVE");
	tag4("LIST");   // 모르는 덩어리는 건너뛰어야 함
	u32(3);
	d.push_back('a'), d.push_back('b'), d.push_back('c'), d.push_back(0);
	tag4("fmt ");
	u32(ext ? 40 : 16);
	u16(ext ? 0xFFFE : (bits == 32 ? 3 : 1));
	u16(nch);
	u32(rate);
	u32(rate * align);
	u16(align);
	u16(bits);
	if (ext)
	{
		u16(22), u16(bits), u32(0);
		u16(bits == 32 ? 3 : 1);
		static const unsigned char rest[14] = {0, 0, 0, 0, 0x10, 0, 0x80, 0, 0, 0xAA, 0, 0x38, 0x9B, 0x71};
		d.insert(d.end(), rest, rest + 14);
	}
	tag4("data");
	u32(static_cast<unsigned>(frames * align));
	for (size_t n = 0; n < frames; n++)
		for (int c = 0; c < nch; c++)
		{
			double v = ch[c][n];
			if (bits == 32)
			{
				float f = static_cast<float>(v);
				unsigned char b[4];
				memcpy(b, &f, 4);
				d.insert(d.end(), b, b + 4);
			}
			else
			{
				long long s = std::llround(v * (bits == 16 ? 32767.0 : 8388607.0));
				for (int k = 0; k < bytes; k++)
					d.push_back(static_cast<unsigned char>((s >> (8 * k)) & 255));
			}
		}
	unsigned riff = static_cast<unsigned>(d.size() - 8);
	memcpy(&d[4], &riff, 4);
	FILE* f = nullptr;
	_wfopen_s(&f, path.c_str(), L"wb");
	fwrite(d.data(), 1, d.size(), f);
	fclose(f);
}

static std::vector<double> Direct(const std::vector<double>& x, const std::vector<double>& h)
{
	std::vector<double> y(x.size(), 0.0);
	for (size_t n = 0; n < x.size(); n++)
		for (size_t k = 0; k < h.size() && k <= n; k++)
			y[n] += h[k] * x[n - k];
	return y;
}

static double MagDb(const std::vector<double>& h, double f, double fs)
{
	std::complex<double> acc = 0;
	for (size_t n = 0; n < h.size(); n++)
		acc += h[n] * std::polar(1.0, -2 * 3.14159265358979323846 * f * n / fs);
	return 20 * std::log10(std::abs(acc));
}

static void TestConvolution()
{
	{
		// 여러 단 분할: 긴 IR · 작은 블록 · 들쭉날쭉한 호출 크기 — 직접 컨볼루션과 같아야 함
		for (int block : {64, 512})
		{
			unsigned seed = 99u + block;
			auto rnd = [&] {
				seed = seed * 1664525u + 1013904223u;
				return (seed >> 8) / 8388608.0 - 1.0;
			};
			std::vector<double> ir(70000);
			for (size_t k = 0; k < ir.size(); k++)
				ir[k] = rnd() * std::exp(-static_cast<double>(k) / 15000.0);
			const int len = 90000;
			std::vector<double> x(len), y(len);
			for (auto& v : x)
				v = rnd();
			Convolver c;
			c.Init(ir, block);
			int done = 0, calls = 0;
			while (done < len)
			{
				int n = (std::min)(len - done, 1 + static_cast<int>((rnd() + 1) * block * 0.75));
				std::copy(x.begin() + done, x.begin() + done + n, y.begin() + done);
				c.Process(y.data() + done, n);
				done += n;
				calls++;
			}
			double worst = 0;
			for (int t : {0, 1, 255, 256, 1023, 1024, 4095, 4096, 16383, 16384, 32767, 32768, 49151, 49152, 65535, 69999, 70000, 89999})
			{
				double ref = 0;
				for (int m = 0; m < static_cast<int>(ir.size()) && m <= t; m++)
					ref += x[t - m] * ir[m];
				worst = (std::max)(worst, std::fabs(ref - y[t]));
			}
			Check(worst < 1e-9, L"multi-level convolution exact (block " + std::to_wstring(block) + L", worst " + std::to_wstring(worst) + L")");
		}
	}

	std::mt19937 rng(7);
	std::uniform_real_distribution<double> u(-1, 1);
	// FFT ↔ 직접 DFT
	{
		const int n = 64;
		std::vector<double> x(n), back(n);
		for (auto& v : x)
			v = u(rng);
		RealFft fft(n);
		std::vector<std::complex<double>> X(n / 2 + 1);
		fft.Forward(x.data(), X.data());
		double err = 0;
		for (int k = 0; k <= n / 2; k++)
		{
			std::complex<double> d = 0;
			for (int t = 0; t < n; t++)
				d += x[t] * std::polar(1.0, -2 * 3.14159265358979323846 * k * t / n);
			err = (std::max)(err, std::abs(d - X[k]));
		}
		fft.Inverse(X.data(), back.data());
		double err2 = 0;
		for (int t = 0; t < n; t++)
			err2 = (std::max)(err2, std::fabs(back[t] - x[t]));
		Check(err < 1e-12 && err2 < 1e-14, L"real FFT matches DFT and inverts");
	}
	// 분할 컨볼루션 = 직접 컨볼루션, 호출 크기가 제멋대로여도 (지연 없음)
	for (int irLen : {1, 37, 256, 3001})
	{
		std::vector<double> h(irLen), x(9000);
		for (auto& v : h)
			v = u(rng);
		for (auto& v : x)
			v = u(rng);
		std::vector<double> want = Direct(x, h), got = x;
		Convolver cv;
		cv.Init(h, 256);
		std::uniform_int_distribution<int> sz(1, 700);
		size_t pos = 0;
		while (pos < got.size())
		{
			int n = (std::min)(static_cast<int>(got.size() - pos), sz(rng));
			cv.Process(got.data() + pos, n);
			pos += n;
		}
		double err = 0;
		for (size_t i = 0; i < x.size(); i++)
			err = (std::max)(err, std::fabs(got[i] - want[i]));
		Check(err < 1e-9, L"partitioned convolution exact, IR " + std::to_wstring(irLen) + L" err " + std::to_wstring(err));
	}
	// WAV 읽기 (16 · 24 · float · EXTENSIBLE)
	std::wstring dir = TempDir();
	{
		std::vector<std::vector<double>> src = {{0.5, -0.25, 0.125, 0}, {-1, 0.75, 0, 0.001}};
		int k = 0;
		for (int bits : {16, 24, 32})
			for (bool ext : {false, true})
			{
				std::wstring p = dir + L"\\fmt" + std::to_wstring(k++) + L".wav";
				WriteWav(p, src, 44100, bits, ext);
				WavData w;
				std::wstring err;
				bool ok = ReadWav(p, w, err);
				double tol = bits == 16 ? 1e-4 : bits == 24 ? 1e-6 : 1e-7;
				bool same = ok && w.channels == 2 && w.sampleRate == 44100 && w.data[0].size() == 4;
				for (int c = 0; same && c < 2; c++)
					for (int n = 0; n < 4; n++)
						same = same && std::fabs(w.data[c][n] - src[c][n]) < tol;
				Check(same, L"read WAV " + std::to_wstring(bits) + L" bit" + (ext ? L" extensible" : L"") + L" " + err);
			}
		WavData w;
		std::wstring err;
		Check(!ReadWav(dir + L"\\missing.wav", w, err) && !err.empty(), L"missing WAV reports error");
		WavData t;
		t.channels = 2;
		t.data = {{1, 0.5, 1e-9, 0, 0}, {0, 0, 0, 1e-3, 0}};
		Check(TrimSilentTail(t) == 1 && t.data[0].size() == 4 && t.data[1].size() == 4, L"silent tail trimmed (-140 dB)");
	}
	// 샘플레이트 변환: 단위 임펄스 44.1k → 48k 는 거의 평탄 (응답 유지)
	{
		std::vector<double> imp(512, 0.0);
		imp[100] = 1;
		std::vector<double> r = ResampleIr(imp, 44100, 48000);
		double worst = 0;
		for (double f : {20.0, 100.0, 1000.0, 5000.0, 10000.0, 18000.0})
			worst = (std::max)(worst, std::fabs(MagDb(r, f, 48000)));
		Check(worst < 0.05, L"resampled IR stays flat, worst " + std::to_wstring(worst));
		std::vector<double> d = ResampleIr(imp, 96000, 48000);
		double w2 = 0;
		for (double f : {20.0, 1000.0, 10000.0, 20000.0})
			w2 = (std::max)(w2, std::fabs(MagDb(d, f, 48000)));
		Check(w2 < 0.05 && d.size() == 304, L"downsampled IR stays flat, worst " + std::to_wstring(w2));
	}
	// GraphicEQ: 최소위상 FIR 이 마디를 따라감
	{
		std::vector<std::pair<double, double>> nodes = {{20, 0}, {100, 6}, {1000, 0}, {3000, -4}, {10000, 2}, {20000, 2}};
		std::vector<double> h = GraphicEqFir(nodes, 48000);
		double worst = 0;
		for (double f : {40.0, 100.0, 300.0, 1000.0, 2000.0, 3000.0, 6000.0, 10000.0, 15000.0})
			worst = (std::max)(worst, std::fabs(MagDb(h, f, 48000) - GraphicEqDb(nodes, f)));
		Check(worst < 0.3, L"GraphicEQ FIR follows nodes, worst " + std::to_wstring(worst));
		// 최소위상: 에너지가 앞에 몰림
		double head = 0, all = 0;
		for (size_t i = 0; i < h.size(); i++)
			(i < 1024 ? head : all) += h[i] * h[i];
		Check(head > 0.99 * (head + all), L"GraphicEQ FIR is front-loaded (minimum phase)");
	}
	// 설정 + 엔진: Convolution 채널 돌림 배정 · MultiConvolution 합 · 잘못된 파일
	{
		std::vector<double> ha = {1.0, 0.5}, hb = {0.0, 0.0, -1.0}, hc = {0.25}, hd = {0.0, 1.0};
		WriteWav(dir + L"\\ab.wav", {ha, {hb[0], hb[1]}}, 48000, 32);
		std::vector<std::vector<double>> four = {{1, 0.5, 0}, {0, 0, -1}, {0.25, 0, 0}, {0, 1, 0}};
		WriteWav(dir + L"\\four ch.wav", four, 48000, 32);
		Context ctx = Stereo();
		Program p = LoadConfigText(L"Convolution: ab.wav", L"t", dir, ctx);
		std::vector<std::vector<double>> in = {{1, 0, 0, 0}, {0, 1, 0, 0}};
		auto out = Run(p, in, 8);
		Check(Near(out[0][0], 1) && Near(out[0][1], 0.5) && Near(out[1][1], 0) && Near(out[1][2], 0),
			L"Convolution maps file channels round-robin");

		p = LoadConfigText(L"MultiConvolution: L = 0 + 0.5*2  R=-6dB*3 + -1*1 \"four ch.wav\"", L"t", dir, ctx);
		Check(p.errorCount() == 0 && p.ops.size() == 1 && p.ops[0].copies.size() == 2, L"MultiConvolution parses");
		out = Run(p, {{1, 0, 0, 0}, {1, 0, 0, 0}}, 8);
		double g6 = std::pow(10.0, -6 / 20.0);
		Check(Near(out[0][0], 1 + 0.125) && Near(out[0][1], 0.5) && Near(out[1][1], g6) && Near(out[1][2], 1.0),
			L"MultiConvolution sums weighted file channels");

		p = LoadConfigText(L"Copy: XL=R\nMultiConvolution: XL four ch.wav\nCopy: L=L+XL", L"t", dir, ctx);
		out = Run(p, {{0, 0, 0, 0}, {1, 0, 0, 0}}, 8);
		Check(p.errorCount() == 0 && Near(out[0][0], 1.25) && Near(out[0][1], 1.5) && Near(out[0][2], -1),
			L"MultiConvolution one-token form uses all file channels");

		p = LoadConfigText(L"MultiConvolution: BL=0 BR=1 ab.wav\nChannel: BL\nPreamp: -3 dB", L"t", dir, ctx);
		Check(p.errorCount() == 0 && p.channelNames.size() == 4, L"MultiConvolution creates virtual targets");

		p = LoadConfigText(L"Convolution: nothere.wav", L"t", dir, ctx);
		Engine e;
		e.Build(p, 48000, 64);
		out = Run(p, in, 8);
		Check(e.Diagnostics().size() == 1 && Near(out[0][0], 1), L"missing IR: error + pass through");
		p = LoadConfigText(L"MultiConvolution: L=0 nothere.wav", L"t", dir, ctx);
		out = Run(p, in, 8);
		Check(Near(out[0][0], 0) && Near(out[1][1], 1), L"missing MultiConvolution IR: target silent, others untouched");
		p = LoadConfigText(L"MultiConvolution: L=x ab.wav", L"t", dir, ctx);
		Check(p.errorCount() == 1, L"MultiConvolution bad file channel is an error");
		p = LoadConfigText(L"Convolution: \\\\server\\share\\a.wav", L"t", dir, ctx);
		Check(p.errorCount() == 1, L"network IR path refused");
		p = LoadConfigText(L"Convolution: ab.wav", L"t", dir, ctx);
		Check(p.files.size() == 1 && EndsWith(p.files[0], L"ab.wav"), L"IR file is watched for changes");

		// 다른 샘플레이트 IR → 바꿔서 씀 (응답 유지)
		std::vector<double> lp(200, 0.0);
		lp[48] = 0.5, lp[49] = 0.5;   // 간단한 저역 통과 (앞에 무음이 있어야 sinc 앞쪽이 안 잘림)
		WriteWav(dir + L"\\lp44.wav", {lp}, 44100, 32);
		Context c48 = Stereo(48000);
		p = LoadConfigText(L"Convolution: lp44.wav", L"t", dir, c48);
		Engine e2;
		e2.Build(p, 48000, 512);
		std::vector<std::vector<double>> imp = {std::vector<double>(4096, 0.0), std::vector<double>(4096, 0.0)};
		imp[0][0] = 1;
		e2.ProcessPlanar(imp, 512);
		std::vector<std::vector<double>> rest = {std::vector<double>(4096, 0.0), std::vector<double>(4096, 0.0)};
		std::vector<double> h(imp[0].begin(), imp[0].begin() + 512);
		double f = 5000, want = 20 * std::log10(std::fabs(std::cos(3.14159265358979323846 * f / 44100)));
		Check(std::fabs(MagDb(h, f, 48000) - want) < 0.05 && !e2.Notes().empty(),
			L"IR at another sample rate is resampled, response kept");

		// 앞에 무음이 없는 IR (최소위상 EQ 등)도 크기가 그대로 · 거의 안 늦음
		std::vector<double> eq(400), one = {1.0};
		for (size_t i = 0; i < eq.size(); i++)
			eq[i] = (i == 0 ? 1.0 : 0.0) + 0.05 * std::pow(0.98, static_cast<double>(i));   // 저음을 올리는 바로 시작하는 IR
		auto delayMs = [](const std::vector<double>& h, double fs) {   // 100 Hz 에서 위상으로 잰 늦음
			std::complex<double> acc = 0;
			for (size_t n = 0; n < h.size(); n++)
				acc += h[n] * std::polar(1.0, -2 * 3.14159265358979323846 * 100 * n / fs);
			return -std::arg(acc) / (2 * 3.14159265358979323846 * 100) * 1000;
		};
		for (double from : {44100.0, 48000.0, 96000.0, 192000.0})
			for (double to : {44100.0, 48000.0, 88200.0, 96000.0, 192000.0, 384000.0})
			{
				if (from == to)
					continue;
				double worst = 0, late = 0;
				for (auto& x : {one, eq})
				{
					WavData w;
					w.channels = 1, w.sampleRate = from, w.data = {x};
					Check(ResampleCutsStart(w, to), L"IR that starts at once is noticed");
					std::vector<double> y = ResampleIr(x, from, to, true);
					for (double hz : {20.0, 100.0, 1000.0, 5000.0, 10000.0, 16000.0, 19000.0})
						worst = (std::max)(worst, std::fabs(MagDb(y, hz, to) - MagDb(x, hz, from)));
					late = (std::max)(late, std::fabs(delayMs(y, to) - delayMs(x, from)));
				}
				Check(worst < 0.05 && late < 0.08, L"IR that starts at once keeps its response " + std::to_wstring(from) + L" -> " +
					std::to_wstring(to) + L", worst " + std::to_wstring(worst) + L" dB, late " + std::to_wstring(late) + L" ms");
			}
		{
			std::vector<double> led(300, 0.0), quiet(300, 0.0);
			led[100] = 1;
			WavData w;
			w.channels = 2, w.sampleRate = 48000, w.data = {led, quiet};
			Check(!ResampleCutsStart(w, 96000) && !ResampleCutsStart(w, 48000), L"IR with silence in front stays linear phase");
			// 좌우가 다른 파일: 왼쪽만 바로 시작해도 둘의 간격 그대로
			WriteWav(dir + L"\\now.wav", {one}, 48000, 32);
			WriteWav(dir + L"\\led.wav", {led}, 48000, 32);
			Context c96 = Stereo(96000);
			Program q = LoadConfigText(L"Channel: L\nConvolution: now.wav\nChannel: R\nConvolution: led.wav", L"t", dir, c96);
			Engine e4;
			e4.Build(q, 96000, 512);
			std::vector<std::vector<double>> hit = {std::vector<double>(2048, 0.0), std::vector<double>(2048, 0.0)};
			hit[0][0] = hit[1][0] = 1;
			e4.ProcessPlanar(hit, 512);
			double gap = delayMs(hit[1], 96000) - delayMs(hit[0], 96000);
			Check(std::fabs(gap - 100 / 48.0) < 0.001, L"separate left/right IR files keep their time gap, " + std::to_wstring(gap));
			Check(std::fabs(MagDb(hit[0], 1000, 96000)) < 0.05 && std::fabs(MagDb(hit[1], 1000, 96000)) < 0.05, L"separate IR files keep their level");
		}

		// GraphicEQ 명령
		p = LoadConfigText(L"GraphicEQ: 20 -6; 20000 -6", L"t", dir, ctx);
		Engine e3;
		e3.Build(p, 48000, 480);
		std::vector<std::vector<double>> g = {std::vector<double>(480, 0.0), std::vector<double>(480, 0.0)};
		g[0][0] = 1;
		e3.ProcessPlanar(g, 480);
		Check(std::fabs(MagDb(g[0], 1000, 48000) + 6) < 0.05, L"GraphicEQ command applies");
	}
}

// ---------- VST3 (테스트 플러그인 DdkTestGain.vst3) ----------
static std::wstring ExeDir()
{
	wchar_t p[MAX_PATH];
	GetModuleFileNameW(nullptr, p, MAX_PATH);
	return DirOf(p);
}

static std::wstring Chunk(float gain, int mode = 0)
{
	std::vector<uint8_t> b(8);
	memcpy(b.data(), &gain, 4);
	memcpy(b.data() + 4, &mode, 4);
	return Base64Encode(b);
}

static void TestVst()
{
	std::wstring plug = ExeDir() + L"\\DdkTestGain.vst3";
	if (GetFileAttributesW(plug.c_str()) == INVALID_FILE_ATTRIBUTES)
	{
		wprintf(L"  (test plug-in missing, skipped)\n");
		return;
	}
	std::wstring lib = L"VSTPlugin: Library \"" + plug + L"\"";
	std::vector<std::vector<double>> in = {{1, 0.5, 0, 0}, {0.25, 0, 0, 0}};
	auto run = [&](const std::wstring& text, const Context& ctx, std::vector<std::vector<double>> x, Engine* keep = nullptr) {
		Program p = LoadConfigText(text, L"t", L".", ctx);
		Engine local;
		Engine& e = keep ? *keep : local;
		e.Build(p, 48000, 64);
		for (auto& c : x)
			c.resize(64, 0.0);
		x.resize(static_cast<size_t>(ctx.outputChannels), std::vector<double>(64, 0.0));
		e.ProcessPlanar(x, 64);
		return std::make_pair(x, p.errorCount() + static_cast<int>(e.Diagnostics().size()));
	};
	Context st = Stereo();
	auto r = run(lib, st, in);
	Check(r.second == 0 && Near(r.first[0][0], 1, 1e-6) && Near(r.first[1][0], 0.25, 1e-6), L"VST3 plug-in loads and processes");
	r = run(lib + L" ChunkData \"" + Chunk(0.5f) + L"\"", st, in);
	Check(r.second == 0 && Near(r.first[0][1], 0.25, 1e-6), L"VST3 ChunkData restores state");
	r = run(lib + L" Gain 0.25", st, in);
	Check(r.second == 0 && Near(r.first[0][0], 0.5, 1e-6), L"VST3 parameter by name");
	r = run(lib + L" 7 1", st, in);
	Check(r.second == 0 && Near(r.first[1][0], 0.5, 1e-6), L"VST3 parameter by ID");
	r = run(L"Channel: R\n" + lib + L" ChunkData \"" + Chunk(2.0f) + L"\"", st, in);
	Check(Near(r.first[0][0], 1, 1e-6) && Near(r.first[1][0], 0.5, 1e-6), L"VST3 follows Channel: selection");

	Context c51 = Stereo();
	c51.inputChannels = c51.outputChannels = 6;
	c51.channelMask = 0x60F;
	r = run(lib + L" Input Stereo Output 5.1", c51, in);
	Check(r.second == 0 && Near(r.first[2][0], 1, 1e-6) && Near(r.first[5][0], 0.25, 1e-6), L"VST3 upmix contract Stereo -> 5.1");
	r = run(lib + L" Input Mono InputChannels R Output Stereo OutputChannels L,-", st, in);
	Check(r.second == 0 && Near(r.first[0][0], 0.25, 1e-6) && Near(r.first[1][0], 0.25, 1e-6) && Near(r.first[0][1], 0, 1e-6),
		L"VST3 channel fill lists");
	r = run(lib + L" StereoInput 1", c51, in);
	Check(r.second == 0 && Near(r.first[4][0], 1, 1e-6), L"VST3 legacy StereoInput upmix");

	Engine crash;
	r = run(lib + L" ChunkData \"" + Chunk(1.0f, 1) + L"\"", st, in, &crash);
	Check(Near(r.first[0][0], 1, 1e-6) && Near(r.first[1][0], 0.25, 1e-6), L"crashing VST3 plug-in is contained (pass through)");

	r = run(L"VSTPlugin: Library \"C:\\nowhere\\x.vst3\"", st, in);
	Check(r.second == 1 && Near(r.first[0][0], 1, 1e-6), L"missing plug-in: error + pass through");
	r = run(lib + L" ChunkData \"%%%\"", st, in);
	Check(r.second == 1, L"bad ChunkData is an error");
	// VST2 (2/2 고정)
	std::wstring plug2 = ExeDir() + L"\\DdkTestGain2.dll";
	std::wstring lib2 = L"VSTPlugin: Library \"" + plug2 + L"\"";
	r = run(lib2 + L" ChunkData \"" + Chunk(0.5f) + L"\"", st, in);
	Check(r.second == 0 && Near(r.first[0][0], 0.5, 1e-6) && Near(r.first[1][0], 0.125, 1e-6), L"VST2 plug-in with ChunkData");
	r = run(lib2 + L" gain 0.25", st, in);
	Check(r.second == 0 && Near(r.first[0][0], 0.5, 1e-6), L"VST2 parameter by name");
	r = run(lib2 + L" 0 1", st, in);
	Check(r.second == 0 && Near(r.first[0][0], 2, 1e-6), L"VST2 parameter by index");
	{
		Program p = LoadConfigText(lib2 + L" ChunkData \"" + Chunk(0.5f) + L"\"", L"t", L".", c51);
		Engine e;
		e.Build(p, 48000, 64);
		std::vector<std::vector<double>> x(6, std::vector<double>(64, 0.0));
		for (auto& c : x)
			c[0] = 1;
		e.ProcessPlanar(x, 64);
		bool noted = false;
		for (auto& n : e.Notes())
			noted = noted || n.find(L"only the first 2") != std::wstring::npos;
		Check(e.Diagnostics().empty() && noted && Near(x[0][0], 0.5, 1e-6) && Near(x[1][0], 0.5, 1e-6) && Near(x[2][0], 1, 1e-6) &&
				Near(x[5][0], 1, 1e-6),
			L"stereo-only VST2 on 5.1: first two channels, the rest untouched + note");
	}
	Engine crash2;
	r = run(lib2 + L" ChunkData \"" + Chunk(1.0f, 1) + L"\"", st, in, &crash2);
	Check(Near(r.first[0][0], 1, 1e-6), L"crashing VST2 plug-in is contained");

	// 보호막 (PluginGuard): 스택 넘침은 두 번째도 · 바꿔 놓은 계산 설정은 되돌림 · 준비 중 터짐 · 기록과 덤프
	{
		wchar_t tmp[MAX_PATH];
		GetTempPathW(MAX_PATH, tmp);
		const std::wstring dir = std::wstring(tmp) + L"ddk_guard_test";
		CreateDirectoryW(dir.c_str(), nullptr);
		WIN32_FIND_DATAW fd;
		HANDLE h = FindFirstFileW((dir + L"\\*").c_str(), &fd);
		if (h != INVALID_HANDLE_VALUE)
		{
			do
				if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY))
					DeleteFileW((dir + L"\\" + fd.cFileName).c_str());
			while (FindNextFileW(h, &fd));
			FindClose(h);
		}
		GuardSetFolder(dir.c_str());
		for (int k = 0; k < 2; k++)
		{
			Engine e;
			r = run(lib + L" ChunkData \"" + Chunk(1.0f, 2) + L"\"", st, in, &e);
			Check(Near(r.first[0][0], 1, 1e-6), k ? L"second VST3 stack overflow is contained too" : L"VST3 stack overflow is contained");
		}
		{
			Engine e;
			r = run(lib2 + L" ChunkData \"" + Chunk(1.0f, 2) + L"\"", st, in, &e);
			Check(Near(r.first[0][0], 1, 1e-6), L"VST2 stack overflow is contained");
		}
		const unsigned int saved = _mm_getcsr();
		_mm_setcsr(saved | 0x8040u);   // 아주 작은 수는 0 으로 (엔진이 쓰는 설정처럼)
		const unsigned int want = _mm_getcsr();
		{
			Engine e;
			r = run(lib + L" ChunkData \"" + Chunk(0.5f, 3) + L"\"", st, in, &e);
			Check(_mm_getcsr() == want && Near(r.first[0][0], 0.5, 1e-6), L"VST3 changing the CPU float settings is undone");
		}
		{
			Engine e;
			r = run(lib2 + L" ChunkData \"" + Chunk(0.5f, 3) + L"\"", st, in, &e);
			Check(_mm_getcsr() == want && Near(r.first[0][0], 0.5, 1e-6), L"VST2 changing the CPU float settings is undone");
		}
		_mm_setcsr(saved);
		{
			Engine e;
			r = run(lib + L" ChunkData \"" + Chunk(1.0f, 4) + L"\"", st, in, &e);
			Check(r.second >= 1 && Near(r.first[0][0], 1, 1e-6), L"VST3 crash while getting ready: error + pass through");
		}
		std::ifstream f(dir + L"\\crash.log", std::ios::binary);
		std::stringstream ss;
		ss << f.rdbuf();
		const std::string log = ss.str();
		int lines = 0, dumps = 0;
		for (char c : log)
			lines += c == '\n';
		h = FindFirstFileW((dir + L"\\*.dmp").c_str(), &fd);
		if (h != INVALID_HANDLE_VALUE)
		{
			do
				dumps++;
			while (FindNextFileW(h, &fd));
			FindClose(h);
		}
		Check(lines >= 4 && log.find("DdkTestGain") != std::string::npos && log.find("0xC00000FD") != std::string::npos &&
				dumps >= 1 && dumps <= 3,
			L"crash.log names the plug-in and the stack overflow, a few dumps are kept");
		GuardSetFolder(nullptr);
	}
	r = run(L"VSTPlugin: Library \"" + ExeDir() + L"\\DdkCheck.exe\"", st, in);
	Check(r.second == 1 && Near(r.first[0][0], 1, 1e-6), L"non-plug-in file refused, pass through");

	Program bad = Load(lib + L" Input Stereo");
	Check(bad.errorCount() == 1, L"Input without Output refused");
	bad = Load(lib + L" ChunkData \"AAAA\" Gain 0.5");
	Check(bad.errorCount() == 1, L"ChunkData and parameters together refused");
	bad = Load(lib + L" Input Mono InputChannels L,R Output Mono");
	Check(bad.errorCount() == 1, L"fill list length must match layout");
}

static void TestCorpus(const std::wstring& root)
{
	wprintf(L"[presets] %s\n", root.c_str());
	std::vector<std::wstring> files;
	Walk(root, files);
	int apo = 0, clean = 0;
	std::vector<std::wstring> notes;
	for (auto& f : files)
	{
		if (!LooksLikeApo(f))
			continue;
		apo++;
		bool fileOk = true;
		for (const Context& ctx : {Stereo(44100), Surround71()})
		{
			Program p = LoadConfig(f, ctx);
			for (auto& d : p.diagnostics)
				if (d.level == Diagnostic::Level::Error)
				{
					fileOk = false;
					notes.push_back(f.substr(root.size()) + L":" + std::to_wstring(d.line) + L" " + d.message);
				}
			// 잡음을 흘려 출력이 유한한지
			Engine e;
			e.Build(p, ctx.sampleRate, 480);
			for (auto& d : e.Diagnostics())
			{
				fileOk = false;
				notes.push_back(f.substr(root.size()) + L":" + std::to_wstring(d.line) + L" " + d.message);
			}
			std::mt19937 rng(1);
			std::uniform_real_distribution<float> dist(-0.5f, 0.5f);
			std::vector<float> io(static_cast<size_t>(480) * ctx.outputChannels);
			bool finite = true;
			for (int k = 0; k < 50 && finite; k++)
			{
				for (auto& v : io)
					v = dist(rng);
				e.Process(io.data(), ctx.outputChannels, io.data(), ctx.outputChannels, 480);
				for (float v : io)
					finite = finite && std::isfinite(v);
			}
			if (!finite)
			{
				fileOk = false;
				notes.push_back(f.substr(root.size()) + L" produced non-finite output");
			}
		}
		clean += fileOk;
	}
	for (auto& n : notes)
		wprintf(L"  note: %s\n", n.c_str());
	wprintf(L"  %d APO preset files, %d read without errors\n", apo, clean);
	Check(apo > 0, L"found preset files");
}

// 오디오 서비스 안 처리 시간 기록: 블록을 돌리고 멈추면 <장치>_<단계>_load.txt 에 블록 수 · 비율이 남음
static void TestHostLoad()
{
	wprintf(L"[host load]\n");
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	std::wstring dir = std::wstring(tmp) + L"ddk_hostload_" + std::to_wstring(GetCurrentProcessId());
	CreateDirectoryW(dir.c_str(), nullptr);
	std::wstring cfg = dir + L"\\config.txt";
	FILE* f = nullptr;
	_wfopen_s(&f, cfg.c_str(), L"wb");
	if (f)
	{
		fputs("Preamp: -1 dB\n", f);
		fclose(f);
	}
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", dir.c_str());
	Context ctx = Stereo();
	ctx.deviceGuid = L"{ABCD-1234}";
	std::wstring loadPath = dir + L"\\abcd-1234_post-mix_load.txt";
	{
		EngineHost h;
		h.Start(ctx, 480, cfg);
		std::vector<float> buf(480 * 2, 0.1f);
		for (int i = 0; i < 50; i++)
			h.Process(buf.data(), buf.data(), 480);
		h.Stop();   // 남은 기록을 씀
	}
	std::string text;
	if (_wfopen_s(&f, loadPath.c_str(), L"rb") == 0 && f)
	{
		char b[1024];
		size_t n = fread(b, 1, sizeof(b), f);
		text.assign(b, n);
		fclose(f);
	}
	Check(text.find("blocks=50\n") != std::string::npos, L"load file counts the processed blocks");
	Check(text.find("periodMs=10.000") != std::string::npos && text.find("over=0") != std::string::npos,
		L"load file has the period and no overruns for a preamp");
	Check(text.find("p999Pct=") != std::string::npos && text.find("totalBlocks=50") != std::string::npos, L"load file percentiles");
	// 타이머 메시지를 계속 보내는 플러그인이 있어도 도는 동안 2초마다 남김
	std::wstring plug = ExeDir() + L"\\DdkTestGain.vst3";
	if (GetFileAttributesW(plug.c_str()) != INVALID_FILE_ATTRIBUTES)
	{
		DeleteFileW(loadPath.c_str());
		if (_wfopen_s(&f, cfg.c_str(), L"wb") == 0 && f)
		{
			fputs(("VSTPlugin: Library \"" + ToUtf8(plug) + "\"\n").c_str(), f);
			fclose(f);
		}
		SetEnvironmentVariableW(L"DDK_TEST_TIMER", L"1");
		EngineHost h;
		h.Start(ctx, 480, cfg);
		std::vector<float> buf(480 * 2, 0.1f);
		bool seen = false;
		for (int i = 0; i < 500 && !seen; i++)
		{
			h.Process(buf.data(), buf.data(), 480);
			Sleep(10);
			seen = GetFileAttributesW(loadPath.c_str()) != INVALID_FILE_ATTRIBUTES;
		}
		h.Stop();
		SetEnvironmentVariableW(L"DDK_TEST_TIMER", nullptr);
		Check(seen, L"load file keeps updating while a plug-in posts timer messages");
	}
	OwnStatusDir();
	DeleteFileW(loadPath.c_str());
	DeleteFileW((dir + L"\\abcd-1234_post-mix.txt").c_str());
	DeleteFileW(cfg.c_str());
	RemoveDirectoryW(dir.c_str());
}

static void TestHostMeter()
{
	wprintf(L"[host meter]\n");
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	std::wstring dir = std::wstring(tmp) + L"ddk_hostmeter_" + std::to_wstring(GetCurrentProcessId());
	CreateDirectoryW(dir.c_str(), nullptr);
	std::wstring cfg = dir + L"\\config.txt";
	FILE* f = nullptr;
	_wfopen_s(&f, cfg.c_str(), L"wb");
	if (f)
	{
		fputs("Preamp: -6 dB\n", f);
		fclose(f);
	}
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", dir.c_str());
	Context ctx = Stereo();
	ctx.deviceGuid = L"{ABCD-5678}";
	auto open = []() -> HANDLE {
		for (const wchar_t* n : {L"Global\\DDALKKAK_EQ_meter_abcd-5678_post-mix", L"Local\\DDALKKAK_EQ_meter_abcd-5678_post-mix"})
			if (HANDLE h = OpenFileMappingW(FILE_MAP_READ, FALSE, n))
				return h;
		return nullptr;
	};
	{
		EngineHost h;
		h.Start(ctx, 480, cfg);
		std::vector<float> buf(480 * 2);
		for (int i = 0; i < 480; i++)
		{
			buf[i * 2] = 0.5f * std::sin(6.2831853f * 1000.0f * i / 48000.0f);   // L: -6 dBFS 사인
			buf[i * 2 + 1] = 0.0f;                                                // R: 조용
		}
		for (int i = 0; i < 5; i++)
		{
			std::vector<float> b = buf;
			h.Process(b.data(), b.data(), 480);
		}
		HANDLE m = open();
		Check(m != nullptr, L"meter shared memory exists while running");
		if (m)
		{
			auto* v = static_cast<const MeterShm*>(MapViewOfFile(m, FILE_MAP_READ, 0, 0, sizeof(MeterShm)));
			Check(v && v->magic == kMeterMagic && v->channels == 2 && v->sampleRate == 48000, L"meter header");
			if (v)
			{
				Check(std::fabs(v->inPeak[0] - 0.5f) < 0.01f && v->inPeak[1] < 1e-6f, L"meter input peak L -6 dBFS, R silent");
				Check(std::fabs(v->outPeak[0] - 0.25f) < 0.01f, L"meter output peak after Preamp -6 dB");
				Check(v->tick > 0 && v->clips == 0, L"meter tick and no clips");
				Check(v->version == kMeterVersion && v->bandCount == kMeterBands && v->bandSeq > 0, L"meter carries the spectrum");
				float before = v->outPeak[0];
				std::vector<float> z(480 * 2, 0.0f);
				for (int i = 0; i < 100; i++)   // 1 초 조용
					h.ProcessSilent(z.data(), 480);
				const float dropDb = 20.0f * std::log10(v->outPeak[0] / before);
				Check(dropDb < -9.0f && dropDb > -15.0f, L"meter falls about 12 dB per second when silent");
				UnmapViewOfFile(v);
			}
			CloseHandle(m);
		}
		h.Stop();
	}
	OwnStatusDir();
	DeleteFileW((dir + L"\\abcd-5678_post-mix_load.txt").c_str());
	DeleteFileW((dir + L"\\abcd-5678_post-mix.txt").c_str());
	DeleteFileW(cfg.c_str());
	RemoveDirectoryW(dir.c_str());
}

static void TestSpectrum()
{
	wprintf(L"[spectrum]\n");
	for (double fs : {44100.0, 48000.0, 96000.0, 192000.0})
		for (int block : {64, 480, 4096})
		{
			SpectrumTap s;
			s.Init(fs);
			float bands[kMeterBands] = {};
			int done = 0;
			std::vector<float> b(static_cast<size_t>(block) * 2);
			long long n = 0;
			for (; n < static_cast<long long>(fs / 2); n += block)
			{
				for (int i = 0; i < block; i++)
					b[i * 2] = b[i * 2 + 1] = static_cast<float>(0.25 * std::sin(6.283185307179586 * 1000.0 * (n + i) / fs));
				done += s.Feed(b.data(), block, 2, bands);
			}
			double sum = 0;
			int top = 0;
			for (int i = 0; i < kMeterBands; i++)
			{
				sum += static_cast<double>(bands[i]) * bands[i];
				if (bands[i] > bands[top])
					top = i;
			}
			const double f = kBandLow * std::pow(kBandHigh / kBandLow, (top + 0.5) / kMeterBands);
			Check(f > 900 && f < 1120 && std::fabs(std::sqrt(sum) - 0.25) < 0.02 && bands[5] < 1e-3f && bands[45] < 1e-3f, L"1 kHz tone lands in its band");
			Check(done >= (std::min)(10, static_cast<int>(fs / 2 / block) - 1), L"updates often enough");
			b.assign(b.size(), std::nanf(""));
			s.Feed(b.data(), block, 2, bands);
			for (long long i = 0; i < static_cast<long long>(fs / 4); i += block)
				s.Feed(nullptr, block, 2, bands);
			Check(bands[top] == 0.0f, L"silence (and NaN) falls to zero");
		}
	// 잡음: 로그 대역이라 높을수록 커짐, 빈 대역 없음
	SpectrumTap s;
	s.Init(48000);
	float bands[kMeterBands] = {};
	std::vector<float> b(480);
	unsigned r = 1;
	for (int k = 0; k < 60; k++)
	{
		for (auto& v : b)
			r = r * 1664525u + 1013904223u, v = static_cast<float>(r >> 8) / 8388608.0f - 1.0f;
		s.Feed(b.data(), 480, 1, bands);
	}
	bool all = true;
	for (float v : bands)
		all = all && v > 1e-4f;
	Check(all && bands[47] > bands[10], L"noise fills every band (mono)");
	LARGE_INTEGER q, t0, t1;
	QueryPerformanceFrequency(&q);
	QueryPerformanceCounter(&t0);
	for (int k = 0; k < 1000; k++)
		s.Feed(b.data(), 480, 1, bands);
	QueryPerformanceCounter(&t1);
	const double us = 1e6 * (t1.QuadPart - t0.QuadPart) / q.QuadPart / 1000;
	wprintf(L"  %.1f us per 10 ms block\n", us);
	Check(us < 500, L"cheap");
}

// ---------- 라우드니스 보정 · 디더 ----------
static std::vector<double> ImpulseDb(Engine& e, const std::vector<double>& freqs, double fs = 48000)
{
	const int n = 1 << (fs > 200000 ? 18 : 16);                      // 낮은 저음의 울림이 다 끝날 만큼
	std::vector<float> b(static_cast<size_t>(n) * 2, 0.0f);
	e.Reset();
	b[0] = b[1] = 1.0f;
	for (int at = 0; at < n; at += 480)
	{
		const int len = (std::min)(480, n - at);
		e.Process(&b[static_cast<size_t>(at) * 2], 2, &b[static_cast<size_t>(at) * 2], 2, len);
	}
	std::vector<double> out;
	for (double f : freqs)
	{
		std::complex<double> acc = 0;
		for (int t = 0; t < n; t++)
			acc += static_cast<double>(b[static_cast<size_t>(t) * 2]) * std::polar(1.0, -2 * 3.14159265358979 * f * t / fs);
		out.push_back(20 * std::log10(std::abs(acc)));
	}
	return out;
}

static void TestLoudness()
{
	wprintf(L"loudness\n");
	// 40 phon 곡선 (ISO 226:2003 표): 20 Hz 99.85 · 1 kHz 40.01 · 12.5 kHz 51.49 dB
	Check(std::fabs(EqualLoudnessSpl(0, 40) - 99.85) < 0.06 && std::fabs(EqualLoudnessSpl(17, 40) - 40.01) < 0.06 &&
		std::fabs(EqualLoudnessSpl(28, 40) - 51.49) < 0.06, L"ISO 226 40 phon contour");
	Program p = Load(L"LoudnessCorrection: State 1 ReferenceLevel 80 ReferenceOffset -10 Attenuation 1");
	Check(p.errorCount() == 0 && p.ops.size() == 1, L"LoudnessCorrection parses");
	Check(Load(L"LoudnessCorrection: State 0").ops.empty(), L"LoudnessCorrection State 0 = off");
	Check(Load(L"LoudnessCorrection: State 1 ReferenceLevel abc").errorCount() == 1, L"LoudnessCorrection bad number");
	{
		const Program apo = Load(L"LoudnessCorrection: State 1 ReferenceLevel 4 ReferenceOffset 0 Attenuation 0.4");
		Check(apo.errorCount() == 0 && apo.ops.size() == 1 && apo.ops[0].loudPhon == 75 && apo.ops[0].loudDb == 4 &&
			apo.ops[0].loudAmount == 0.4, L"EqualizerAPO ReferenceLevel = Windows volume at 75 dB SPL");
	}
	Engine e;
	e.Build(p, 48000, 480);
	Check(e.UsesVolume() && e.Notes().empty(), L"LoudnessCorrection is processed");
	std::vector<double> fs(kIsoFreqs, kIsoFreqs + 29);
	double worst = 0;
	for (double v : ImpulseDb(e, fs))
		worst = (std::max)(worst, std::fabs(v));
	Check(worst < 0.05, L"unknown volume = no correction");
	e.SetVolume(-10);
	worst = 0;
	for (double v : ImpulseDb(e, fs))
		worst = (std::max)(worst, std::fabs(v));
	Check(worst < 0.05, L"reference volume = flat");
	// 볼륨을 낮춤: 내린 만큼까지 합친 실제 크기(1 kHz) 에서 곡선이 등청감 차이와 맞고, 어디도 0 dB 를 안 넘음
	for (double vol : {-20.0, -30.0, -38.0})
	{
		e.SetVolume(static_cast<float>(vol));
		auto r = ImpulseDb(e, fs);
		const double phon = 80 + (vol + 10) + r[17];
		double err = 0, top = -100;
		for (int i = 0; i < 29; i++)
		{
			const double want = (EqualLoudnessSpl(i, phon) - phon) - (EqualLoudnessSpl(i, 80) - 80);
			err = (std::max)(err, std::fabs((r[i] - r[17]) - want));
			top = (std::max)(top, r[i]);
		}
		Check(err < 0.9, L"loudness follows ISO 226 at volume " + std::to_wstring(vol) + L" (err " + std::to_wstring(err) + L")");
		Check(top < 0.05 && top > -0.3, L"loudness never boosts above 0 dB (top " + std::to_wstring(top) + L")");
		Check(r[2] > r[17] + 3, L"bass is kept when the volume goes down");
	}
	// 세기 반 = 보정 반쯤 · 볼륨을 움직여도 끊기지 않음 (1 kHz 사인의 샘플 사이 변화가 그대로)
	Engine half;
	half.Build(Load(L"LoudnessCorrection: State 1 ReferenceLevel 80 ReferenceOffset 0 Attenuation 0.5"), 48000, 480);
	half.SetVolume(-20);
	Engine full;
	full.Build(Load(L"LoudnessCorrection: State 1 ReferenceLevel 80 ReferenceOffset 0 Attenuation 1"), 48000, 480);
	full.SetVolume(-20);
	auto rh = ImpulseDb(half, fs), rf = ImpulseDb(full, fs);
	Check(rh[4] - rh[17] > 0.3 * (rf[4] - rf[17]) && rh[4] - rh[17] < 0.6 * (rf[4] - rf[17]), L"Attenuation 0.5 = about half");
	full.SetVolume(0);
	full.Reset();
	std::vector<float> b(480 * 2);
	double jump = 0, prev = 0, prev2 = 0;
	for (int k = 0; k < 200; k++)
	{
		if (k == 50)
			full.SetVolume(-40);
		for (int i = 0; i < 480; i++)
			b[i * 2] = b[i * 2 + 1] = 0.5f * std::sin(6.283185307f * 100.0f * (k * 480 + i) / 48000.0f);
		full.Process(b.data(), 2, b.data(), 2, 480);
		for (int i = 0; i < 480; i++)
		{
			const double x = b[i * 2];
			if (k > 10)
				jump = (std::max)(jump, std::fabs(x - 2 * prev + prev2));   // 2차 차분 = 딱 소리
			prev2 = prev;
			prev = x;
		}
	}
	Check(jump < 0.0005, L"volume change is smooth (2nd difference " + std::to_wstring(jump) + L")");
}

// 사인을 넣고 (왼쪽 amp, 오른쪽 amp*right) 안정된 뒤 왼쪽 출력에서 want Hz 의 크기 (진폭)
static std::vector<double> SineOut(const std::wstring& line, double hz, double amp, const std::vector<double>& want,
	double right = 1, double fs = 48000)
{
	Engine e;
	e.Build(Load(line), fs, 480);
	const int n = static_cast<int>(fs);              // 1 초 (정수 Hz 면 창이 딱 맞음)
	std::vector<float> b(static_cast<size_t>(n) * 4);
	for (int t = 0; t < 2 * n; t++)
	{
		const double s = amp * std::sin(2 * 3.14159265358979 * hz * t / fs);
		b[static_cast<size_t>(t) * 2] = static_cast<float>(s);
		b[static_cast<size_t>(t) * 2 + 1] = static_cast<float>(s * right);
	}
	for (int at = 0; at < 2 * n; at += 480)
		e.Process(&b[static_cast<size_t>(at) * 2], 2, &b[static_cast<size_t>(at) * 2], 2, (std::min)(480, 2 * n - at));
	std::vector<double> out;
	for (double f : want)
	{
		std::complex<double> acc = 0;
		for (int t = n; t < 2 * n; t++)
			acc += static_cast<double>(b[static_cast<size_t>(t) * 2]) * std::polar(1.0, -2 * 3.14159265358979 * f * t / fs);
		out.push_back(2 * std::abs(acc) / n);
	}
	return out;
}


static double Db(double v) { return 20 * std::log10(v + 1e-300); }

static void TestKeyShift()
{
	wprintf(L"[key shift]\n");
	Program p = Load(L"KeyShift: Semitones -2.5");
	Check(p.errorCount() == 0 && p.ops.size() == 1 && p.ops[0].semitones == -2.5, L"KeyShift parses");
	Check(Load(L"KeyShift: Semitones 13").errorCount() == 1 && Load(L"KeyShift: x").errorCount() == 1, L"KeyShift bad number");
	const double tau = 6.283185307179586;
	auto run = [](double semi, double fs, int block, int channels, const std::vector<std::vector<double>>& in) {
		KeyShift k;
		k.Init(semi, fs, channels);
		auto out = in;
		for (size_t at = 0; at < out[0].size(); at += static_cast<size_t>(block))
		{
			double* x[2] = {&out[0][at], channels > 1 ? &out[1][at] : nullptr};
			k.Process(x, static_cast<int>((std::min)(out[0].size() - at, static_cast<size_t>(block))));
		}
		return out;
	};
	auto tone = [&](const std::vector<double>& x, double hz, double fs, size_t from, size_t to) {   // Hann 창으로 그 주파수의 크기와 위상
		std::complex<double> a = 0;
		double w = 0;
		for (size_t i = from; i < to; i++)
		{
			const double h = 0.5 - 0.5 * std::cos(tau * static_cast<double>(i - from) / static_cast<double>(to - from));
			a += x[i] * h * std::polar(1.0, -tau * hz * static_cast<double>(i) / fs);
			w += h;
		}
		return a * 2.0 / w;
	};
	for (double fs : {44100.0, 48000.0, 96000.0})
	{
		const int L = KeyShift::LatencyFor(fs), n = static_cast<int>(fs * 2);
		Check(L < 0.13 * fs, L"latency under 0.13 s");
		std::vector<std::vector<double>> in(2, std::vector<double>(static_cast<size_t>(n)));
		const double notes[4] = {110, 440, 554.37, 3000};
		for (int i = 0; i < n; i++)
			for (double f : notes)
			{
				in[0][static_cast<size_t>(i)] += 0.1 * std::sin(tau * f * i / fs);
				in[1][static_cast<size_t>(i)] += 0.05 * std::sin(tau * f * i / fs + 0.7);
			}
		auto same = run(0, fs, 480, 2, in);
		double worst = 0;
		for (int i = L; i < n; i++)
			worst = (std::max)(worst, std::fabs(same[0][static_cast<size_t>(i)] - in[0][static_cast<size_t>(i - L)]));
		Check(worst == 0, L"0 semitones: only later");
		for (double semi : {-6.0, -3.0, -1.0, 1.0, 2.0, 6.0})
		{
			auto out = run(semi, fs, 480, 2, in);
			const double r = std::pow(2.0, semi / 12);
			const size_t a = static_cast<size_t>(n) / 2, b = static_cast<size_t>(n);
			std::vector<double> rest(out[0].begin(), out[0].end());
			for (double f : notes)
			{
				const auto l = tone(out[0], f * r, fs, a, b), q = tone(out[1], f * r, fs, a, b);
				Check(std::fabs(Db(std::abs(l) / 0.1)) < 0.3, L"every note moved, same loudness");
				double ph = std::arg(q / l) - 0.7;
				Check(std::fabs(ph) < 0.05 && std::fabs(Db(std::abs(q) / std::abs(l)) + 6.02) < 0.2, L"left and right keep their relation");
				for (size_t i = a; i < b; i++)
					rest[i] -= (l * std::polar(1.0, tau * f * r * static_cast<double>(i) / fs)).real();
			}
			double noise = 0;
			for (size_t i = a + 1000; i < b - 1000; i++)
				noise += rest[i] * rest[i];
			const double db = 10 * std::log10(noise / static_cast<double>(b - a) / 0.02 + 1e-30);
			Check(db < -40, L"little else added");
			if (db >= -40)
				wprintf(L"  fs %g semi %g: rest %.1f dB\n", fs, semi, db);
		}
		// 박자는 그대로: 0.25초마다 나는 짧은 소리가 Latency 만큼만 늦게
		std::vector<std::vector<double>> beat(1, std::vector<double>(static_cast<size_t>(n)));
		for (int i = 0; i < n; i++)
		{
			const double t = std::fmod(i / fs, 0.25) - 0.1;
			beat[0][static_cast<size_t>(i)] = std::exp(-t * t / (2 * 0.012 * 0.012)) * std::sin(tau * 700 * i / fs);
		}
		for (double semi : {-5.0, 5.0})
		{
			auto out = run(semi, fs, 441, 1, beat);
			for (int k = 3; k < 6; k++)
			{
				double e = 0, m = 0;
				for (int i = static_cast<int>(k * 0.25 * fs) + L; i < static_cast<int>((k + 1) * 0.25 * fs) + L && i < n; i++)
					e += out[0][static_cast<size_t>(i)] * out[0][static_cast<size_t>(i)], m += (i - L - k * 0.25 * fs) * out[0][static_cast<size_t>(i)] * out[0][static_cast<size_t>(i)];
				Check(std::fabs(m / e / fs - 0.1) < 0.004, L"beats stay in time");
			}
		}
		auto fine = run(3, fs, 64, 2, in), coarse = run(3, fs, 4096, 2, in);
		Check(fine == coarse, L"block size does not matter");
		LARGE_INTEGER q0, q1, qf;
		QueryPerformanceFrequency(&qf);
		QueryPerformanceCounter(&q0);
		run(3, fs, 480, 2, in);
		QueryPerformanceCounter(&q1);
		wprintf(L"  fs %g: %.2f %% of real time, %.0f ms late\n", fs, 100.0 * static_cast<double>(q1.QuadPart - q0.QuadPart) / static_cast<double>(qf.QuadPart) / 2, 1000.0 * L / fs);
	}
	// 조용해지면 완전히 0, 다시 처음부터
	{
		std::vector<std::vector<double>> in(1, std::vector<double>(96000, 0.0));
		for (int i = 0; i < 20000; i++)
			in[0][static_cast<size_t>(i)] = 0.3 * std::sin(tau * 500 * i / 48000);
		auto out = run(4, 48000, 480, 1, in);
		double left = 0;
		for (size_t i = 40000; i < out[0].size(); i++)
			left = (std::max)(left, std::fabs(out[0][i]));
		Check(left < 1e-9, L"silence stays silent");
	}
	// 앱이 쓰는 줄 (app/core/stems.py lines): 보컬은 빠지고, 드럼은 음이 그대로, 나머지만 옮겨지고, 둘이 같은 때 나옴
	{
		Program q = Load(L"StemSplit: Delay 600 Auto\nCopy: L=L+-1*VOCL+-1*DRUML R=R+-1*VOCR+-1*DRUMR\nChannel: L R\nKeyShift: Semitones 2\n"
			L"Channel: DRUML DRUMR\nKeyShift: Semitones 0\nChannel: all\nCopy: L=L+DRUML R=R+DRUMR\nChannel: all");
		Check(q.errorCount() == 0 && q.diagnostics.empty(), L"the app's karaoke lines parse");
		Engine e;
		e.Build(q, 48000, 480);
		StemFrame f;
		e.SetStemSource(&f);
		const int n = 96000;
		std::vector<float> dry(960), drum(480), voc(480), zero(480), out(960);
		std::vector<double> all;
		for (int t = 0; t < n; t += 480)
		{
			for (int i = 0; i < 480; i++)
			{
				const double s = (t + i) / 48000.0, hit = std::fmod(s, 0.25) < 0.02 ? 0.5 * std::sin(tau * 5000 * s) : 0;
				drum[static_cast<size_t>(i)] = static_cast<float>(hit);
				voc[static_cast<size_t>(i)] = static_cast<float>(0.2 * std::sin(tau * 700 * s));
				dry[static_cast<size_t>(i) * 2] = dry[static_cast<size_t>(i) * 2 + 1] =
					static_cast<float>(hit + voc[static_cast<size_t>(i)] + 0.2 * std::sin(tau * 1000 * s));
			}
			f.dry = dry.data();
			for (int k = 0; k < 12; k++)
				f.stems[k] = k < 2 ? drum.data() : k == 6 || k == 7 ? voc.data() : zero.data();
			e.Process(dry.data(), 2, out.data(), 2, 480);
			for (int i = 0; i < 480; i++)
				all.push_back(out[static_cast<size_t>(i) * 2]);
		}
		const size_t a = 48000, b = 96000;
		Check(std::fabs(Db(std::abs(tone(all, 1000 * std::pow(2.0, 2 / 12.0), 48000, a, b)) / 0.2)) < 0.3, L"the band moves");
		Check(std::abs(tone(all, 700, 48000, a, b)) < 0.002 && std::abs(tone(all, 700 * std::pow(2.0, 2 / 12.0), 48000, a, b)) < 0.002, L"the voice is gone");
		const size_t L = static_cast<size_t>(KeyShift::LatencyFor(48000));
		Check(std::abs(tone(all, 5000, 48000, 60000 + L, 60960 + L)) > 0.4 && std::abs(tone(all, 5000, 48000, 61500 + L, 62460 + L)) < 0.02, L"drums keep their pitch and stay in time");
	}
	// 듣는 중에 키를 바꿔도 끊기지 않음 (새 엔진이 준비될 때까지 예전 소리)
	{
		wchar_t tmp[MAX_PATH];
		GetTempPathW(MAX_PATH, tmp);
		const std::wstring cfg = std::wstring(tmp) + L"ddk_key.txt";
		auto write = [&](int semi) {
			FILE* f = nullptr;
			_wfopen_s(&f, (cfg + L".tmp").c_str(), L"wb");
			fprintf(f, "KeyShift: Semitones %d\n", semi);
			fclose(f);
			MoveFileExW((cfg + L".tmp").c_str(), cfg.c_str(), MOVEFILE_REPLACE_EXISTING);
		};
		write(1);
		EngineHost h;
		h.Start(Stereo(), 480, cfg);
		std::vector<float> x(960);
		int64_t t = 0;
		double low = 1;
		auto blocks = [&](int n) {
			std::vector<double> all;
			for (int b = 0; b < n; b++)
			{
				for (int i = 0; i < 480; i++, t++)
					x[static_cast<size_t>(i) * 2] = x[static_cast<size_t>(i) * 2 + 1] = static_cast<float>(0.3 * std::sin(tau * 1000 * static_cast<double>(t) / 48000));
				h.Process(x.data(), x.data(), 480);
				double e = 0;
				for (int i = 0; i < 480; i++)
					e += x[static_cast<size_t>(i) * 2] * x[static_cast<size_t>(i) * 2], all.push_back(x[static_cast<size_t>(i) * 2]);
				low = (std::min)(low, std::sqrt(e / 480));
			}
			return all;
		};
		blocks(60);
		low = 1;
		write(4);
		h.WaitForReload(3000);
		blocks(4);
		write(-3);                                        // 준비하는 중에 또 바꿈
		h.WaitForReload(3000);
		auto out = blocks(60);
		Check(low > 0.12, L"no gap while the key changes");
		Check(std::abs(tone(out, 1000 * std::pow(2.0, -3 / 12.0), 48000, 14400, 28800)) > 0.28, L"and the last key wins");
		h.Stop();
		DeleteFileW(cfg.c_str());
	}
}

static void TestBassHarmonics()
{
	wprintf(L"[bass harmonics]\n");
	Program p = Load(L"BassHarmonics: Freq 120 Amount 60 Original 40");
	Check(p.errorCount() == 0 && p.ops.size() == 1 && p.ops[0].bassHarmonics.freq == 120 && p.ops[0].bassHarmonics.amount == 60 && p.ops[0].bassHarmonics.original == 40, L"BassHarmonics parse");
	Check(Load(L"BassHarmonics: Freq nan").errorCount() == 1, L"bad numbers");

	auto run = [](const std::wstring& line, double fs, std::vector<float> x, int block) {
		Engine e;
		e.Build(Load(line.c_str(), Stereo(fs)), fs, block);
		for (size_t at = 0; at + static_cast<size_t>(block) * 2 <= x.size(); at += static_cast<size_t>(block) * 2)
			e.Process(&x[at], 2, &x[at], 2, block);
		return x;
	};
	auto wave = [](double fs, double hz, double seconds, auto level) {
		const int n = static_cast<int>(fs * seconds) / 480 * 480;
		std::vector<float> x(static_cast<size_t>(n) * 2);
		for (int i = 0; i < n; i++)
			x[static_cast<size_t>(i) * 2] = x[static_cast<size_t>(i) * 2 + 1] = static_cast<float>(level(i / fs) * std::sin(6.283185307179586 * hz * i / fs));
		return x;
	};
	auto rms = [](const std::vector<float>& x, double fs, double from, double to) {
		double s = 0;
		int n = 0;
		for (int i = static_cast<int>(from * fs); i < static_cast<int>(to * fs); i++, n++)
			s += static_cast<double>(x[static_cast<size_t>(i) * 2]) * x[static_cast<size_t>(i) * 2];
		return 10 * std::log10(s / n + 1e-20);
	};
	auto tone = [](const std::vector<float>& x, double hz, double fs) {
		std::complex<double> a = 0;
		const int n = static_cast<int>(x.size() / 2), len = static_cast<int>(fs / 5), from = n - len;
		for (int i = from; i < n; i++)
			a += static_cast<double>(x[static_cast<size_t>(i) * 2]) * std::polar(1.0, -6.283185307179586 * hz * i / fs);
		return std::abs(a) * 2 / len;
	};
	for (double fs : {8000.0, 44100.0, 48000.0, 96000.0, 192000.0})
	{
		const std::wstring at = L" at " + std::to_wstring(static_cast<int>(fs));
		// 작은 스피커용 저음: 60 Hz → 120 · 180 Hz, 원래 저음은 고른 만큼, 저음이 아니면 그대로
		const auto low = wave(fs, 60, 2, [](double) { return 0.25; }), mid = wave(fs, 500, 2, [](double) { return 0.25; });
		const auto y = run(L"BassHarmonics: Freq 80 Amount 50", fs, low, 480);
		Check(std::fabs(Db(tone(y, 60, fs) / 0.25)) < 0.1 && tone(y, 120, fs) > 0.25 * 0.03 && tone(y, 180, fs) > 0.25 * 0.04 && tone(y, 420, fs) < 0.25 * 0.002, L"bass harmonics" + at);
		Check(tone(run(L"BassHarmonics: Freq 80 Amount 0 Original 0", fs, low, 480), 60, fs) < 0.25 * 0.55 && std::fabs(Db(tone(run(L"BassHarmonics: Freq 80 Amount 100 Original 0", fs, mid, 480), 500, fs) / 0.25)) < 0.1, L"original bass / mids untouched" + at);
	}
	// 노브를 돌려 새로 만들어져도 툭 튀지 않게: Vital 의 저음 컴프레서는 눌린 뒤에 들려줌
	{
		const double fs = 48000;
		Engine comp, plain;
		comp.Build(Load(L"VitalDSP: Process 60 Bass -60 BassComp 30", Stereo(fs)), fs, 480);
		plain.Build(Load(L"VitalDSP: Process 60 Bass -60 BassComp 0", Stereo(fs)), fs, 480);
		Check(comp.WarmFrames() == 2880 && plain.WarmFrames() == 0, L"Bass Comp settles before it is heard");
		Engine low;                       // 가상 저음도: 거르개가 차오르기 전에는 배음이 비어 있음
		low.Build(Load(L"BassHarmonics: Freq 80 Amount 50", Stereo(fs)), fs, 480);
		Check(low.WarmFrames() == 2880, L"bass harmonics settle before they are heard");
	}
	// 이상한 값이 와도 멈추지 않고, 블록 크기가 달라도 같은 소리
	auto loud = wave(48000, 1000, 1, [](double t) { return std::fmod(t, 0.25) < 0.05 ? 0.95 : 0.05; });
	const wchar_t* both = L"BassHarmonics: Freq 100 Amount 80 Original 50";
	Check(run(both, 48000, loud, 480) == run(both, 48000, loud, 32), L"same for any block size");
	auto bad = loud;
	bad[1000] = std::numeric_limits<float>::quiet_NaN(), bad[1003] = std::numeric_limits<float>::infinity();
	bad = run(both, 48000, bad, 480);
	Check(std::all_of(bad.end() - 9600, bad.end(), [](float v) { return std::isfinite(v); }) && rms(bad, 48000, 0.75, 1) > -30, L"recovers from NaN");
}

static void TestTube()
{
	wprintf(L"[tube]\n");
	Program p = Load(L"Tube: Warm 60 Clear 20");
	Check(p.errorCount() == 0 && p.ops.size() == 1 && p.ops[0].tube.warm == 60 && p.ops[0].tube.clear == 20, L"Tube parses");
	Check(Load(L"Tube: Warm x").errorCount() == 1, L"Tube bad number");

	auto run = [](const std::wstring& line, double fs, double hz, double level, double seconds) {
		Engine e;
		e.Build(Load(line.c_str(), Stereo(fs)), fs, 480);
		const int n = static_cast<int>(fs * seconds) / 480 * 480;
		std::vector<float> x(static_cast<size_t>(n) * 2);
		for (int i = 0; i < n; i++)
			x[static_cast<size_t>(i) * 2] = x[static_cast<size_t>(i) * 2 + 1] = static_cast<float>(level * std::sin(6.283185307179586 * hz * i / fs));
		for (int at = 0; at < n; at += 480)
			e.Process(&x[static_cast<size_t>(at) * 2], 2, &x[static_cast<size_t>(at) * 2], 2, 480);
		return x;
	};
	auto tone = [](const std::vector<float>& x, double hz, double fs) {
		std::complex<double> a = 0;
		const int n = static_cast<int>(x.size() / 2), len = static_cast<int>(fs / 5), from = n - len;
		for (int i = from; i < n; i++)
			a += static_cast<double>(x[static_cast<size_t>(i) * 2]) * std::polar(1.0, -6.283185307179586 * hz * i / fs);
		return std::abs(a) * 2 / len;
	};
	for (const wchar_t* k : {L"Tube: Warm 30", L"Tube: Warm 100 Clear 100", L"Tube: Warm 0 Clear 60"})
		for (double fs : {8000.0, 32000.0, 44100.0, 48000.0, 88200.0, 96000.0, 176400.0, 192000.0})
		{
			const double level = 0.25;
			auto x = run(k, fs, 500, level, 1);
			const double f1 = tone(x, 500, fs);
			double peak = 0;
			for (float v : x)
				peak = (std::max)(peak, std::isfinite(v) ? std::fabs(static_cast<double>(v)) : 1e9);
			Check(std::fabs(Db(f1 / level)) < 5 && peak < 1, std::wstring(k) + L" at " + std::to_wstring(static_cast<int>(fs)) + L" (" + std::to_wstring(Db(f1 / level)) + L" dB)");
		}
	// 배음: 잰 기기와 같은 양 (1 kHz -12 dBFS, 2차 · 3차 dBc). 따뜻함 0 이면 배음 없음
	const double want[3][3] = {{30, -34.7, -51.3}, {50, -29.2, -40.2}, {100, -16.9, -19.6}};
	for (const auto& w : want)
	{
		auto x = run(L"Tube: Warm " + std::to_wstring(static_cast<int>(w[0])), 48000, 1000, std::pow(10.0, -12 / 20.0), 1);
		const double f1 = tone(x, 1000, 48000), h2 = Db(tone(x, 2000, 48000) / f1), h3 = Db(tone(x, 3000, 48000) / f1);
		Check(std::fabs(h2 - w[1]) < 0.6 && std::fabs(h3 - w[2]) < 1.5, L"harmonics like the measured unit at " + std::to_wstring(static_cast<int>(w[0])) + L" (" + std::to_wstring(h2) + L" / " + std::to_wstring(h3) + L" dB)");
	}
	auto clean = run(L"Tube: Warm 0 Clear 100", 48000, 1000, 0.25, 1);
	Check(tone(clean, 2000, 48000) < 0.25e-5, L"clear alone adds no harmonics");
	// 또렷함: 잰 기기와 같은 모양 (1 kHz 를 기준으로 한 크기 차, dB)
	for (double fs : {44100.0, 48000.0, 192000.0})
	{
		const auto rise = [&](const wchar_t* k, double hz) { return Db(tone(run(k, fs, hz, 0.05, 1), hz, fs) / tone(run(k, fs, 100, 0.05, 1), 100, fs)); };
		const double mid = rise(L"Tube: Warm 0 Clear 50", 7000), top = rise(L"Tube: Warm 0 Clear 100", 7000), low = rise(L"Tube: Warm 0 Clear 100", 700);
		Check(std::fabs(mid - 3.9) < 0.3 && std::fabs(top - 15.2) < 0.6 && std::fabs(low - 1.0) < 0.3, L"clear shape at " + std::to_wstring(static_cast<int>(fs)) + L" (" + std::to_wstring(mid) + L" / " + std::to_wstring(top) + L" / " + std::to_wstring(low) + L" dB)");
	}
	// 고음 덜기 · 직류 빼기: 잰 기기와 같은 음색 (1 kHz 를 기준으로 한 크기 차, dB. 작은 소리). 표에 없는 샘플레이트도 비슷하게
	for (double fs : {44100.0, 48000.0, 64000.0, 96000.0, 192000.0, 384000.0})
	{
		const auto drop = [&](const wchar_t* k, double hz) { return Db(tone(run(k, fs, hz, 0.002, 1), hz, fs) / tone(run(k, fs, 1000, 0.002, 1), 1000, fs)); };
		const double full = drop(L"Tube: Warm 100", 10000), some = drop(L"Tube: Warm 30", 10000), low = drop(L"Tube: Warm 30", 20);
		Check(std::fabs(full + 2.08) < 0.25 && std::fabs(some + 0.2) < 0.1 && std::fabs(low + 0.57) < 0.05, L"warm darkens the top like the measured unit at " + std::to_wstring(static_cast<int>(fs)) + L" (" + std::to_wstring(full) + L" / " + std::to_wstring(some) + L" / " + std::to_wstring(low) + L" dB)");
	}
	// 이상한 값이 와도 돌아오고, 블록 크기가 달라도 같은 소리
	auto play = [](std::vector<float> x, int block, const wchar_t* line = L"Tube: Warm 50 Clear 50") {
		Engine e;
		e.Build(Load(line, Stereo(48000)), 48000, block);
		for (size_t at = 0; at + static_cast<size_t>(block) * 2 <= x.size(); at += static_cast<size_t>(block) * 2)
			e.Process(&x[at], 2, &x[at], 2, block);
		return x;
	};
	std::vector<float> noise(96000);
	for (size_t i = 0; i < noise.size(); i++)
		noise[i] = static_cast<float>(0.5 * std::sin(0.05 * static_cast<double>(i / 2)) + 0.2 * std::sin(0.9 * static_cast<double>(i / 2)));
	Check(play(noise, 480) == play(noise, 32), L"same for any block size");
	// 앞에 다른 단계가 있어도 (진공관이 이상한 값을 가리면 앞 단계가 망가진 채 남아 소리가 안 돌아옴)
	for (const wchar_t* k : {L"Tube: Warm 50 Clear 50", L"Filter: ON PK Fc 100 Hz Gain 6 dB Q 1\nTube: Warm 50", L"BassHarmonics: Freq 80 Amount 50\nVitalDSP: Process 40 Bass -12\nTube: Warm 30\nLimiter: Ceiling -0.1"})
	{
		auto bad = noise;
		bad[1000] = std::numeric_limits<float>::quiet_NaN(), bad[1003] = std::numeric_limits<float>::infinity();
		bad = play(bad, 480, k);
		const double hz = 0.05 * 48000 / 6.283185307179586, good = tone(play(noise, 480, k), hz, 48000);
		Check(std::all_of(bad.end() - 9600, bad.end(), [](float v) { return std::isfinite(v) && std::fabs(v) < 2; }) && good > 0.2 && std::fabs(Db(tone(bad, hz, 48000) / good)) < 0.1, std::wstring(L"recovers from NaN: ") + k);
	}
	Engine e;
	e.Build(Load(L"Tube: Warm 30"), 48000, 480);
	Check(e.WarmFrames() == Tube::kLatency && e.TailFrames() > Tube::kLatency, L"tube warm-up and tail");
	auto off = run(L"Tube: Warm 0 Clear 0", 48000, 500, 0.3, 0.2);
	Check(std::fabs(off[2001 * 2] - 0.3 * std::sin(6.283185307179586 * 500 * 2001 / 48000)) < 1e-5, L"0 and 0 is untouched");
}

static void TestDeEsser()
{
	wprintf(L"[de-esser]\n");
	Program p = Load(L"DeEsser: Amount 60 Freq 6500");
	Check(p.errorCount() == 0 && p.ops.size() == 1 && p.ops[0].deEsser.amount == 60 && p.ops[0].deEsser.freq == 6500, L"DeEsser parses");
	Check(Load(L"DeEsser: Amount x").errorCount() == 1, L"DeEsser bad number");
	// 목소리 대신: 모음 = 200 Hz 톱니 비슷한 배음, 치찰음 = 7 kHz 톤. level = 전체 크기
	auto run = [](const wchar_t* line, double voice, double ess, double level, double fs, std::vector<float>& in) {
		Engine e;
		e.Build(Load(line), fs, 480);
		const int n = static_cast<int>(fs) / 480 * 480;
		in.assign(static_cast<size_t>(n) * 2, 0.0f);
		for (int i = 0; i < n; i++)
		{
			double v = 0;
			for (int k = 1; k <= 10; k++)
				v += voice * std::sin(6.283185307 * 200 * k * i / fs) / k;
			v += ess * std::sin(6.283185307 * 7000 * i / fs);
			in[static_cast<size_t>(i) * 2] = static_cast<float>(level * v);
			in[static_cast<size_t>(i) * 2 + 1] = static_cast<float>(level * v * 0.5);
		}
		std::vector<float> out = in;
		for (int at = 0; at < n; at += 480)
			e.Process(&out[static_cast<size_t>(at) * 2], 2, &out[static_cast<size_t>(at) * 2], 2, 480);
		return out;
	};
	auto tone = [](const std::vector<float>& x, double hz, double fs, int c) {
		std::complex<double> a = 0;
		const int n = static_cast<int>(x.size() / 2), from = n / 2;
		for (int i = from; i < n; i++)
			a += static_cast<double>(x[static_cast<size_t>(i) * 2 + c]) * std::polar(1.0, -6.283185307 * hz * i / fs);
		return std::abs(a) * 2 / (n - from);
	};
	std::vector<float> in;
	auto out = run(L"DeEsser: Amount 60 Freq 7000", 0.3, 0.005, 1, 48000, in);
	Check(std::equal(out.begin() + 48000, out.end(), in.begin() + 48000), L"nothing to reduce = bit-exact");
	double start = 0;   // 무음에서 막 시작하는 순간
	for (size_t i = 0; i < 48000; i++)
		start = (std::max)(start, static_cast<double>(std::fabs(out[i] - in[i])));
	Check(start < 0.003, L"barely touches the very start (" + std::to_wstring(start) + L")");
	double cut[3] = {};
	int k = 0;
	for (double level : {1.0, 0.1, 0.03})
	{
		out = run(L"DeEsser: Amount 60 Freq 7000", 0.1, 0.3, level, 48000, in);
		cut[k] = Db(tone(out, 7000, 48000, 0) / tone(in, 7000, 48000, 0));
		const double right = Db(tone(out, 7000, 48000, 1) / tone(in, 7000, 48000, 1));
		const double low = Db(tone(out, 400, 48000, 0) / tone(in, 400, 48000, 0));
		Check(cut[k] < -8 && cut[k] > -10 && std::fabs(right - cut[k]) < 0.01 && std::fabs(low) < 0.2, L"loud sibilance is reduced, voice stays, both sides the same (" +
			std::to_wstring(cut[k]) + L" dB, 400 Hz " + std::to_wstring(low) + L")");
		k++;
	}
	Check(std::fabs(cut[0] - cut[2]) < 0.1, L"the same at any volume");
	for (double fs : {44100.0, 96000.0, 192000.0})
	{
		out = run(L"DeEsser: Amount 60 Freq 7000", 0.1, 0.3, 1, fs, in);
		Check(std::fabs(Db(tone(out, 7000, fs, 0) / tone(in, 7000, fs, 0)) - cut[0]) < 0.3, L"the same at " + std::to_wstring(static_cast<int>(fs)) + L" Hz");
	}
	double weak = Db(tone(run(L"DeEsser: Amount 20 Freq 7000", 0.1, 0.3, 1, 48000, in), 7000, 48000, 0) / tone(in, 7000, 48000, 0));
	Check(weak < -2 && weak > -4, L"Amount sets how much (" + std::to_wstring(weak) + L" dB)");
	Engine flat;
	flat.Build(Load(L"DeEsser: Amount 100"), 48000, 480);
	flat.SetMeasuring(true);
	Check(std::fabs(ImpulseDb(flat, {7000})[0]) < 1e-6, L"not in the measured response");
}

static void TestLevelMatch()
{
	wprintf(L"[level match]\n");
	Check(Load(L"LevelMatch: On").levelMatch && !Load(L"LevelMatch: Off").levelMatch && Load(L"LevelMatch: On").errorCount() == 0, L"LevelMatch parses");
	Context pre = Stereo();
	pre.stage = L"pre-mix";
	Check(!Load(L"LevelMatch: On", pre).levelMatch, L"only after the mix, like the rest");
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	std::wstring dir = std::wstring(tmp) + L"ddk_level_" + std::to_wstring(GetCurrentProcessId());
	CreateDirectoryW(dir.c_str(), nullptr);
	std::wstring cfg = dir + L"\\config.txt";
	auto write = [&](const char* text) {
		FILE* f = nullptr;
		if (_wfopen_s(&f, cfg.c_str(), L"wb") == 0 && f)
			fputs(text, f), fclose(f);
	};
	write("LevelMatch: On\n");
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", dir.c_str());
	Context ctx = Stereo();
	ctx.deviceGuid = L"{ABCD-1EE1}";
	auto map = [](const wchar_t* what, DWORD access, size_t size) -> void* {
		for (const wchar_t* ns : {L"Global\\", L"Local\\"})
			if (HANDLE h = OpenFileMappingW(access, FALSE, (std::wstring(ns) + L"DDALKKAK_EQ_" + what + L"_abcd-1ee1_post-mix").c_str()))
			{
				void* v = MapViewOfFile(h, access, 0, 0, size);
				CloseHandle(h);
				return v;
			}
		return nullptr;
	};
	{
		EngineHost h;
		h.Start(ctx, 480, cfg);
		auto* m = static_cast<const MeterShm*>(map(L"meter", FILE_MAP_READ, sizeof(MeterShm)));
		auto* c = static_cast<CtlShm*>(map(L"ctl", FILE_MAP_WRITE, sizeof(CtlShm)));
		Check(m && c && c->magic == kCtlMagic, L"the app can open the control memory");
		if (m && c)
		{
			int t = 0;
			std::vector<float> in(960), out(960);
			auto late = [&](int from) {   // out 이 정확히 0.1초 늦은 원음인지
				float worst = 0;
				for (int i = from; i < 480; i++)
				{
					const int at = t - 480 + i - 4800;
					worst = (std::max)(worst, std::fabs(out[static_cast<size_t>(i) * 2] - (at < 0 ? 0.0f : 0.5f * static_cast<float>(std::sin(6.283185307 * 1000 * at / 48000)))));
				}
				return worst;
			};
			auto play = [&](int blocks) {
				double worst = 0;   // 옆 샘플과의 크기 비율이 튀는지는 마지막 크기로
				for (int b = 0; b < blocks; b++)
				{
					for (int i = 0; i < 480; i++, t++)
						in[static_cast<size_t>(i) * 2] = 0.5f * static_cast<float>(std::sin(6.283185307 * 1000 * t / 48000)), in[static_cast<size_t>(i) * 2 + 1] = 0;
					out = in;
					h.Process(out.data(), out.data(), 480);
				}
				for (float v : out)
					worst = (std::max)(worst, static_cast<double>(std::fabs(v)));
				return Db(worst / 0.5);
			};
			play(5);
			Check(late(0) == 0, L"silent for the first 0.1 s (no leak of the undelayed sound)");
			play(100);
			Check(late(0) == 0 && !h.Transparent(), L"no request yet = the original, 0.1 s late");
			Check(m->levelSeq == 10, L"one slot per 0.1 s");
			const double lufs = -0.691 + 10 * std::log10(m->level[9]);
			Check(std::fabs(lufs + 9.03) < 0.1 && std::fabs(m->levelPeak[9] - 0.5) < 1e-3, L"1 kHz -6 dBFS on one side = -9.0 LUFS (" + std::to_wstring(lufs) + L")");
			c->glideMs = 500, c->gainDb = -6, c->tick = GetTickCount64();
			const double mid = play(25), end = play(30);
			Check(mid < -2 && mid > -4 && std::fabs(end + 6) < 0.05 && std::fabs(m->levelGain + 6) < 1e-3, L"glides to the wanted level (" + std::to_wstring(mid) + L", " + std::to_wstring(end) + L" dB)");
			Check(std::fabs(-0.691 + 10 * std::log10(m->level[(m->levelSeq - 1) % kLevelSlots]) - lufs) < 0.1, L"measures before the change");
			c->gainDb = std::numeric_limits<float>::quiet_NaN();
			play(5);
			Check(std::fabs(play(1) + 6) < 0.05, L"ignores a broken value");
			c->glideMs = 0, c->gainDb = -500;
			play(10);
			Check(std::fabs(m->levelGain - kLevelMin) < 1e-3, L"keeps the level in range");
			c->gainDb = 4;
			play(5);
			Check(std::fabs(play(5) - 4) < 0.05, L"raises a quiet song");
			c->gainDb = 9;   // 0.5 를 9 dB 키우면 넘침
			play(10);
			float top = 0;
			for (float v : out)
				top = (std::max)(top, std::fabs(v));
			Check(top <= 0.9901f && top > 0.97f && std::fabs(play(30) - Db(0.99 / 0.5)) < 0.05, L"never raises into clipping");
			c->gainDb = -6, c->tick = GetTickCount64() - 20000;   // 앱이 꺼짐
			play(10);
			const double back = play(500);
			Check(std::fabs(back) < 1e-6 && late(0) == 0, L"returns to the original when the app is gone");
			c->tick = GetTickCount64(), c->glideMs = 0;
			play(10);
			write("Preamp: 0 dB\n");
			Check(h.WaitForReload(5000), L"reload");
			play(300);   // 스템이 늦춰 뒀을 소리까지 지나면 완전히 빠짐
			const uint32_t seq = m->levelSeq;
			play(20);
			Check(out == in && m->levelSeq == seq, L"off = original, not measured");
			// 한 번에 긴 블록
			write("LevelMatch: On\n");
			Check(h.WaitForReload(5000), L"reload");
			play(10);
			std::vector<float> longer(9600 * 2, 0.25f);
			c->tick = GetTickCount64();
			h.Process(longer.data(), longer.data(), 9600);
			Check(std::fabs(longer.back() - 0.25 * std::pow(10.0, -6 / 20.0)) < 1e-4, L"long blocks too");
		}
		if (m)
			UnmapViewOfFile(m);
		if (c)
			UnmapViewOfFile(c);
		h.Stop();
	}
	OwnStatusDir();
	DeleteFileW((dir + L"\\abcd-1ee1_post-mix_load.txt").c_str());
	DeleteFileW((dir + L"\\abcd-1ee1_post-mix.txt").c_str());
	DeleteFileW(cfg.c_str());
	RemoveDirectoryW(dir.c_str());
}

// 0.1초 미리 보고 큰 소리를 나가기 전에 줄이는지 (LevelStage 를 바로)
static void TestLevelGuard()
{
	wprintf(L"[level guard]\n");
	const double fs = 48000;
	auto m = std::make_unique<MeterShm>();
	auto run = [&](LevelStage& st, CtlShm& c, double amp, int blocks, std::vector<float>& out, int& t) {
		std::vector<float> x(960);
		for (int b = 0; b < blocks; b++)
		{
			for (int i = 0; i < 480; i++, t++)
				x[static_cast<size_t>(i) * 2] = x[static_cast<size_t>(i) * 2 + 1] = static_cast<float>(amp * std::sin(6.283185307 * 1000 * t / fs));
			const float* y = st.Run(x.data(), 480, true, &c, m.get());
			for (int i = 0; i < 480; i++)
				out.push_back(y[static_cast<size_t>(i) * 2]);
		}
	};
	auto top = [](const std::vector<float>& v, size_t from, size_t to) {
		float p = 0;
		for (size_t i = from; i < to && i < v.size(); i++)
			p = (std::max)(p, std::fabs(v[i]));
		return Db(p);
	};
	// 1 kHz 두 쪽 진폭 a = 20log10(a) LUFS. 조용하다가 0.8 (-1.9 LUFS) 이 갑자기 들어옴, 막을 크기 -8
	for (float boost : {0.0f, 6.0f})
	{
		LevelStage st;
		st.Init(fs, 2, 480, 2.2);
		CtlShm c = {};
		c.gainDb = boost, c.glideMs = 300, c.guardLufs = -8, c.song = 1, c.playing = 1;
		std::vector<float> out;
		int t = 0;
		run(st, c, 0.02, 100, out, t);
		Check(std::fabs(top(out, 40000, 48000) - (Db(0.02) + boost)) < 0.05, L"quiet part keeps its level");
		const size_t on = out.size() + 4800;   // 큰 소리가 나가기 시작하는 자리
		run(st, c, 0.8, 100, out, t);
		const double first = top(out, on, on + 960), rest = top(out, on + 960, out.size());
		Check(first < -7.0 && std::fabs(rest + 8) < 0.15, L"a sudden loud part is already down when it comes out (" + std::to_wstring(first) + L", " + std::to_wstring(rest) + L" dB)");
		run(st, c, 0.1, 100, out, t);
		Check(std::fabs(top(out, out.size() - 4800, out.size()) - (Db(0.1) + st.Db())) < 0.05 && std::fabs(st.Db() - (-8 - Db(0.8))) < 0.15, L"stays there for the rest of the song");
		// 새 곡: 앞 곡의 큰 소리는 잊고, 이미 나온 만큼만 되돌아봄
		c.song = 2, c.songMs = 700;
		run(st, c, 0.1, 100, out, t);
		Check(std::fabs(st.Db() - boost) < 1e-6, L"the next song starts over");
		c.playing = 0;
		run(st, c, 0.8, 50, out, t);
		Check(std::fabs(st.Db() - boost) < 1e-6 || boost > 0, L"paused: other sounds do not change it");
		run(st, c, 0.1, 50, out, t);
		run(st, c, 0.8, 100, out, t);
		c.playing = 1, c.song = 3, c.songMs = 700;   // 앱이 늦게 알림: 새 곡은 이미 0.7초 나옴
		run(st, c, 0.8, 5, out, t);
		Check(std::fabs(st.Db() - (-8 - Db(0.8))) < 0.15, L"looks back at what already played of the new song");
		c.guardLufs = std::numeric_limits<float>::quiet_NaN(), c.song = 4, c.songMs = 0, c.gainDb = 0;
		run(st, c, 0.3, 60, out, t);
		Check(std::fabs(st.Db()) < 1e-6, L"a broken guard is ignored");
	}
	// 스템처럼 스스로 늦추는 쪽: GainFor 가 같은 소리에 같은 배수를 줌
	{
		LevelStage st;
		st.Init(fs, 2, 480, 2.2);
		CtlShm c = {};
		c.guardLufs = -8, c.song = 1, c.playing = 1;
		std::vector<float> in, out, other;
		std::vector<float> x(960);
		const int D = 28800;   // 0.6초
		for (int b = 0; b < 300; b++)
		{
			for (int i = 0; i < 480; i++)
			{
				const int k = b * 480 + i;
				in.push_back(static_cast<float>((k < 60000 ? 0.05 : 0.8) * std::sin(0.13 * k)));
				x[static_cast<size_t>(i) * 2] = x[static_cast<size_t>(i) * 2 + 1] = in.back();
			}
			const float* y = st.Run(x.data(), 480, true, &c, m.get());
			for (int i = 0; i < 480; i++)
			{
				const int at = b * 480 + i - D;
				out.push_back(y[static_cast<size_t>(i) * 2]);
				other.push_back(at < 0 ? 0.0f : in[static_cast<size_t>(at)] * st.GainFor(i - D));
			}
		}
		float worst = 0;
		for (size_t i = D; i < out.size(); i++)
			worst = (std::max)(worst, std::fabs(other[i] - out[i - D + 4800]));
		Check(worst < 1e-6f, L"a longer delay gets the same gain for the same sound (" + std::to_wstring(worst) + L")");
	}
}

static void TestVital()
{
	wprintf(L"vital dsp\n");
	Program p = Load(L"VitalDSP: Process 50 Bass -30 BassComp 10 MidHi 3500 LCFreq 8000 LCGain 15 Expander 20 Harmonics 1 Gain -2");
	Check(p.errorCount() == 0 && p.ops.size() == 1 && p.ops[0].vital.bass == -30 && p.ops[0].vital.gainDb == -2, L"VitalDSP parses");
	Check(Load(L"VitalDSP: Process abc").errorCount() == 1, L"VitalDSP bad number");
	p = Load(L"VitalDSP: Process 50 Bass 40 Drive -3.5 Split 1 Soft 60");
	Check(p.errorCount() == 0 && p.ops[0].vital.drive == -3.5 && p.ops[0].vital.split == 1 && p.ops[0].vital.soft == 60, L"VitalDSP Drive · Split parses");
	auto resp = [](const std::wstring& line, std::vector<double> fs) {
		Engine e;
		e.Build(Load(line), 48000, 480);
		e.SetMeasuring(true);
		return ImpulseDb(e, fs);
	};
	double worst = 0;
	for (double v : resp(L"VitalDSP: Process 0 Bass 80 LCGain 0 Expander 0 Harmonics 0", {20, 50, 200, 1000, 5000, 20000}))
		worst = (std::max)(worst, std::fabs(v));
	Check(worst < 1e-4, L"Process 0 = untouched");
	// 원본(Mk3-T)에 시험 신호를 통과시켜 잰 값 (48 kHz, -60 dBFS, 빈 설정을 뺀 dB. 입력단의 3 Hz 고역통과는 넣음)
	const std::vector<double> at = {20, 30, 40, 57, 80, 120, 250, 1000, 3000, 6000, 10000, 16000, 20000};
	struct Real { const wchar_t* knobs; std::vector<double> db; };
	const std::vector<Real> real = {
		{L"Process 70 Bass 0 MidHi 2000", {0.39, -1.21, -4.92, -22.47, -4.92, -1.53, -0.36, -0.68, 1.48, 4.8, 6.64, 7.26, 7.18}},
		{L"Process 70 Bass -100 MidHi 2000", {9.79, 12.28, 13.89, 14.06, 11.67, 7.62, 1.46, -1.42, 1.19, 4.71, 6.6, 7.25, 7.17}},
		{L"Process 70 Bass -20 MidHi 2000", {2.96, 3.31, 3.37, 2.4, 0.75, -0.3, -0.55, -0.66, 1.37, 4.75, 6.62, 7.26, 7.18}},
		{L"Process 70 Bass 20 MidHi 2000", {-0.2, 0.3, 1.04, 1.95, 1.94, 1.39, 0.62, -0.27, 1.51, 4.8, 6.63, 7.26, 7.18}},
		{L"Process 70 Bass 100 MidHi 2000", {2.95, 6.04, 8.08, 8.9, 7.38, 4.81, 1.85, 0.2, 1.59, 4.81, 6.64, 7.26, 7.18}},
		{L"Process 40 Bass -12 MidHi 2000", {0.62, 0.4, -0.08, -0.91, -0.98, -0.65, -0.38, -0.47, 0.24, 2, 3.24, 3.71, 3.64}},
		{L"Process 100 Bass 0 MidHi 1100", {0.96, -0.52, -3.83, -12.94, -4.32, -1.14, 0, 0.38, 5.03, 7.89, 8.8, 8.86, 8.66}},
		{L"Process 100 Bass 0 MidHi 5000", {1, -0.42, -3.58, -13.26, -4.85, -1.5, -0.33, -1.1, -0.59, 2.76, 5.95, 8.21, 8.58}},
		{L"Process 100 Bass 0 MidHi 22000", {1.01, -0.37, -3.47, -13.35, -5.07, -1.65, -0.45, -1.19, -2.51, -3.12, -4.1, -6.04, 3.16}},
		{L"Process 0 LCGain 50 LCFreq 2593.4", {-0.1, -0.04, -0.02, -0.01, -0.01, 0, -0.01, -0.24, 0.29, 1.3, 1.55, 1.63, 1.67}},
		{L"Process 0 LCGain 80 LCFreq 2593.4", {-0.1, -0.04, -0.02, -0.01, -0.01, -0.01, -0.03, -0.97, 1.94, 4.49, 5, 5.15, 5.21}},
		{L"Process 0 LCGain 100 LCFreq 3366.6", {-0.1, -0.04, -0.02, -0.01, -0.01, -0.01, -0.03, -0.8, 0.35, 4.89, 6.42, 7, 7.13}},
		{L"Process 100 Bass -50 MidHi 2800 Drive 5.61", {13.3, 15.87, 17.52, 17.72, 15.31, 11.14, 3.86, -3, 2.3, 8.04, 11.11, 12.5, 12.55}},
		{L"Process 100 Bass -50 MidHi 2800 Drive -7.478", {4.93, 6.59, 7.76, 7.7, 5.57, 2.62, 0.04, -0.57, -0.03, 1.87, 3.64, 4.62, 4.68}},
		{L"Process 0 Bass 0 Split 1 Soft 50", {3.6, 5.04, 6.08, 6.03, 4.14, 1.74, -0.11, -0.56, -0.87, -1.04, -1.28, -2.14, -3.83}},
		{L"Process 100 Bass 50 MidHi 2800 Split 1 Soft 50", {8.33, 13, 16.1, 16.76, 13.13, 7.77, 2.26, -0.59, 0.11, 3.67, 6.03, 6.43, 4.77}},
		{L"Process 50 Bass 30 MidHi 2800 Split 1 Soft 100", {3.14, 3.42, 2.98, 4.77, 5.29, 3.15, 0.25, -1.01, -0.99, 0.79, 2.35, 2.47, 0.8}},
		{L"Process 0 Bass 0 Split 1 Soft 30 Drive -15.55", {0.12, 0.31, 0.43, 0.35, 0.06, -0.14, -0.22, -0.25, -0.3, -0.33, -0.37, -0.51, -0.8}},
		{L"Process 50 Bass 30 MidHi 2800 Split 1 Soft 50 Drive 5.61", {4.35, 4.7, 4.29, 6.07, 6.48, 4.06, 0.51, -1.24, -1.63, -0.05, 1.26, 0.53, 0.25}},
		{L"Process 85 Bass 65 MidHi 6000 LCGain 60 LCFreq 2791 Drive 1.967", {7.34, 10.9, 13.02, 13.66, 11.7, 8.25, 3.38, -0.57, 0.17, 4.23, 7.32, 10.01, 10.63}}};
	for (const Real& c : real)
	{
		auto r = resp(std::wstring(L"VitalDSP: ") + c.knobs, at);
		double err = 0;
		for (size_t i = 0; i < at.size(); i++)
			err = (std::max)(err, std::fabs((std::max)(r[i], -20.0) - (std::max)(c.db[i], -20.0)));
		Check(err < 0.12, std::wstring(L"matches the original: ") + c.knobs + L" (max err " + std::to_wstring(err) + L" dB)");
	}
	// 샘플레이트가 달라도 같은 소리 (전화 음질은 그 샘플레이트에 있는 소리만)
	for (double fs : {8000.0, 16000.0, 44100.0, 88200.0, 96000.0, 192000.0, 384000.0})
		for (const Real* c : {&real[1], &real[6], &real[7], &real[8], &real[11], &real[13], &real[15], &real[19]})
		{
			Engine e;
			e.Build(Load(std::wstring(L"VitalDSP: ") + c->knobs), fs, 480);
			e.SetMeasuring(true);
			auto r = ImpulseDb(e, at, fs);
			double err = 0;
			for (size_t i = 0; i < at.size(); i++)
				if (at[i] < 0.46 * fs)
					err = (std::max)(err, std::fabs((std::max)(r[i], -20.0) - (std::max)(c->db[i], -20.0)));
			Check(err < 0.08, std::wstring(c->knobs) + L" at " + std::to_wstring(static_cast<int>(fs)) + L" (max err " + std::to_wstring(err) + L" dB)");
		}
	// 어떤 샘플레이트에서도 큰 소리에 튀지 않고, 소리가 끝나면 조용해짐 (배음 · 저음 컴프레서까지 켜고)
	for (double fs : {8000.0, 11025.0, 16000.0, 22050.0, 44100.0, 48000.0, 96000.0, 192000.0, 384000.0})
		for (const wchar_t* knobs : {L"Process 100 Bass -100 BassComp 100 MidHi 22000 Drive 5.61 LCGain 100 LCFreq 20000 Expander 100", L"Process 100 Bass 100 BassComp 20 MidHi 1000 LCGain 100 LCFreq 2000",
				 L"Process 60 Bass 80 Split 1 Soft 100 BassComp 50 Drive 5.61"})
		{
			Engine e;
			e.Build(Load(std::wstring(L"VitalDSP: Harmonics 1 ") + knobs), fs, 480);
			std::vector<float> b(960);
			double most = 0, left = 0;
			const int blocks = static_cast<int>(2 * fs / 480), loud = blocks / 8;
			for (int k = 0; k < blocks; k++)
			{
				for (int i = 0; i < 480; i++)
					b[static_cast<size_t>(i) * 2] = b[static_cast<size_t>(i) * 2 + 1] = k < loud ? (std::fmod((k * 480 + i) * 70 / fs, 1) < 0.5 ? 1.0f : -1.0f) : 0.0f;
				e.Process(b.data(), 2, b.data(), 2, 480);
				for (float v : b)
					(k < blocks * 7 / 8 ? most : left) = (std::max)(k < blocks * 7 / 8 ? most : left, std::isfinite(v) ? std::fabs(static_cast<double>(v)) : 1e9);
			}
			Check(most > 0.5 && most < 60 && left < 1e-6, std::wstring(L"stays calm at ") + std::to_wstring(static_cast<int>(fs)) + L" Hz: " + knobs + L" (" + std::to_wstring(most) + L", " + std::to_wstring(left) + L")");
		}
	// 끄기: Bass 를 끄면 저음은 중역과 같은 크기, Mid-Hi 를 끄면 저음만 남고 나머지는 원음 그대로 · 중고역 배음도 없음
	auto noBass = resp(L"VitalDSP: Process 60 BassOn 0 Bass 80", {20, 57, 200});
	Check(std::fabs(noBass[0] - noBass[2]) < 0.1 && std::fabs(noBass[1] - noBass[2]) < 0.1, L"BassOn 0 = bass untouched");
	worst = 0;
	for (double v : resp(L"VitalDSP: Process 100 MidHiOn 0 BassOn 0 Harmonics 1", {20, 50, 200, 1000, 5000, 20000}))
		worst = (std::max)(worst, std::fabs(v));
	Check(worst < 1e-4, L"both off = flat");
	auto onlyBass = resp(L"VitalDSP: Process 100 MidHiOn 0 Bass -100", {57, 1000, 10000}), withHigh = resp(L"VitalDSP: Process 100 Bass -100", {57, 500});
	Check(onlyBass[0] > 15 && std::fabs(onlyBass[0] - withHigh[0] + withHigh[1]) < 1.5 && std::fabs(onlyBass[1]) < 1 && std::fabs(onlyBass[2]) < 0.3,
		L"MidHiOn 0 keeps the bass (" + std::to_wstring(onlyBass[0]) + L" dB)");
	double off = 0;                                              // 원본도 80 Hz 에서 0.65 dB 움직임
	for (const wchar_t* side : {L"-1", L"1"})
	{
		auto t0 = resp(L"VitalDSP: Process 100 Bass 0", {20, 80, 120, 300}), t1 = resp(std::wstring(L"VitalDSP: Process 100 Bass ") + side, {20, 80, 120, 300});
		for (size_t i = 0; i < t0.size(); i++)
			off = (std::max)(off, std::fabs(t0[i] - t1[i]));
	}
	Check(off < 0.7, L"bass knob leaves the centre smoothly (" + std::to_wstring(off) + L" dB)");
	// 저음 컴프레서: 원본에서 잰 눌림 (Process 60 · Mid-Hi 2.8 kHz, 양쪽 같은 사인파 -54 ~ -6 dBFS 에서 6 dB 간격, 나온 크기 dB)
	auto level = [&](const std::wstring& line, double hz, double amp, double right = 1) { return Db(SineOut(line, hz, amp, {hz}, right)[0] / amp); };
	struct Press { const wchar_t* knobs; double hz; std::vector<double> db; };
	for (const Press& c : {Press{L"Bass -100 BassComp 20", 50, {12.69, 12.69, 12.62, 12.48, 12.18, 11.47, 9.95, 7.34, 3.8}},
			 Press{L"Bass -100 BassComp 30", 50, {12.69, 12.65, 12.49, 12.09, 11.15, 9.23, 6.31, 2.52, 2.11}},
			 Press{L"Bass -100 BassComp 80", 50, {12.69, 12.26, 10.21, 6.96, 2.81, 2.17, 2.17, 2.16, 2.11}},
			 Press{L"Bass -100 BassComp 30", 80, {10.04, 10.04, 9.93, 9.54, 8.77, 7.15, 4.44, 1.5, 0.16}},
			 Press{L"Bass 100 BassComp 20", 80, {5.01, 5.01, 4.99, 4.93, 4.77, 4.42, 3.58, 2.11, 0.55}},
			 Press{L"Bass 100 BassComp 50", 80, {5.01, 5.01, 4.81, 4.16, 2.79, 1.04, -0.31, -0.9, -0.91}},
			 Press{L"Bass 0 BassComp 50", 100, {-2.39, -2.39, -2.39, -2.39, -2.43, -2.58, -3.27, -3.27, -3.27}}})
	{
		double err = 0;
		for (size_t i = 0; i < c.db.size(); i++)
			err = (std::max)(err, std::fabs(level(std::wstring(L"VitalDSP: Harmonics 1 Process 60 MidHi 2800 ") + c.knobs, c.hz, std::pow(10.0, (-54 + 6 * static_cast<double>(i)) / 20)) - c.db[i]));
		Check(err < 0.15, std::wstring(L"presses like the original: ") + c.knobs + L" at " + std::to_wstring(static_cast<int>(c.hz)) + L" Hz (max err " + std::to_wstring(err) + L" dB)");
	}
	// 큰 저음만 누르고 작은 소리 · 고음은 그대로
	const std::wstring bass = L"VitalDSP: Process 100 Bass -60 ";
	const double loud = level(bass, 50, 0.2) - level(bass + L"BassComp 80", 50, 0.2);
	const double quiet = level(bass, 50, 0.0005) - level(bass + L"BassComp 80", 50, 0.0005);
	const double high = level(bass, 8000, 0.2) - level(bass + L"BassComp 80", 8000, 0.2);
	Check(loud > 9 && std::fabs(quiet) < 0.1 && std::fabs(high) < 0.05, L"bass compressor (loud " + std::to_wstring(loud) + L", quiet " +
		std::to_wstring(quiet) + L", high " + std::to_wstring(high) + L")");
	// Drive 를 올리면 컴프레서도 그만큼 크게 봄. 저음을 나누면 컴프레서는 Tight 만 누르고, 앞에서 커진 소리를 봄 (원본에서 잰 값, -42 ~ -6 dBFS)
	for (const Press& c : {Press{L"Bass -100 Drive 5.61", 50, {17.33, 17.33, 17.32, 17.3, 17.2, 16.8, 14.97}},
			 Press{L"Bass -100 BassComp 30 Drive 5.61", 50, {16.72, 15.74, 13.67, 10.32, 5.46, 4.51, 4.43}},
			 Press{L"Bass -100 BassComp 30 Drive -15.55", 50, {3.66, 3.66, 3.62, 3.5, 3.22, 2.61, 1.62}},
			 Press{L"Split 1 Soft 100 Bass 0 Process 0 BassComp 100", 50, {8.45, 8.45, 8.45, 8.45, 8.45, 8.45, 8.44}},
			 Press{L"Split 1 Soft 0 Bass 100 BassComp 30", 100, {2.52, 2.45, 2.25, 1.84, 0.99, -0.18, -1.36}},
			 Press{L"Split 1 Soft 100 Bass 100 BassComp 30", 100, {8.18, 8, 7.58, 6.75, 5.63, 4.48, 3.32}}})
	{
		double err = 0;
		for (size_t i = 0; i < c.db.size(); i++)
			err = (std::max)(err, std::fabs(level(std::wstring(L"VitalDSP: Harmonics 1 Process 60 MidHi 2800 ") + c.knobs, c.hz, std::pow(10.0, (-42 + 6 * static_cast<double>(i)) / 20)) - c.db[i]));
		Check(err < 0.15, std::wstring(L"drives like the original: ") + c.knobs + L" (max err " + std::to_wstring(err) + L" dB)");
	}
	// Split 이 꺼져 있으면 Soft 는 상관없음, Bass 를 끄면 나누기도 꺼짐
	Check(resp(L"VitalDSP: Process 60 Bass 30 Soft 80", at) == resp(L"VitalDSP: Process 60 Bass 30", at) &&
		resp(L"VitalDSP: Process 60 BassOn 0 Split 1 Soft 80", at) == resp(L"VitalDSP: Process 60 BassOn 0", at), L"Soft needs Split and Bass");
	// 좌우를 더한 소리를 봄 (원본과 같음): 한쪽만 = 절반 크기의 양쪽, 뒤집힌 소리는 안 눌림. 한 채널만 골라 걸면 양쪽 같은 소리처럼
	const std::wstring press = bass + L"BassComp 40";
	const double none = level(bass, 50, 0.05), alone = level(press, 50, 0.05, 0), half = level(press, 50, 0.025), whole = level(press, 50, 0.05);
	Check(std::fabs(alone - half) < 0.01 && std::fabs(level(press, 50, 0.05, -1) - none) < 0.06 && whole < alone - 1, L"bass compressor hears left + right (" +
		std::to_wstring(none - alone) + L", " + std::to_wstring(none - whole) + L" dB)");
	Check(std::fabs(level(L"Channel: L\n" + press, 50, 0.05, 0) - whole) < 0.01, L"one channel is pressed like both");
	// 풀리는 모습: 큰 저음 0.5초가 끝난 뒤 100 · 200 · 300 · 600 ms. 많이 눌렀으면 0.3초쯤 닫혀 있다가 열리고, 조금 눌렀으면 바로 풀리기 시작함
	auto after = [&](const std::wstring& line) {
		std::vector<double> at50;
		for (const std::wstring& one : {line, bass})
		{
			Engine e;
			e.Build(Load(one), 48000, 480);
			std::vector<float> y(96000 * 2);
			for (int i = 0; i < 96000; i++)
				y[static_cast<size_t>(i) * 2] = y[static_cast<size_t>(i) * 2 + 1] = static_cast<float>((i < 24000 ? 0.2 : 0.002) * std::sin(2 * 3.14159265358979 * 50 * i / 48000));
			for (size_t i = 0; i < 96000; i += 480)
				e.Process(&y[i * 2], 2, &y[i * 2], 2, 480);
			for (int ms : {100, 200, 300, 600})     // 그때부터 한 주기 (20 ms) 의 크기
			{
				std::complex<double> acc = 0;
				for (int i = 24000 + ms * 48; i < 24000 + ms * 48 + 960; i++)
					acc += static_cast<double>(y[static_cast<size_t>(i) * 2]) * std::polar(1.0, -2 * 3.14159265358979 * 50 * i / 48000);
				at50.push_back(Db(std::abs(acc)));
			}
		}
		for (size_t i = 0; i < 4; i++)
			at50[i] -= at50[i + 4];
		return at50;
	};
	for (const auto& [comp, want] : {std::pair<const wchar_t*, std::vector<double>>{L"BassComp 80", {-9.41, -10.58, -10.5, -0.66}}, {L"BassComp 30", {-1.32, -0.69, -0.39, -0.09}}})
	{
		const auto got = after(bass + comp);
		double err = 0;
		for (size_t i = 0; i < 4; i++)
			err = (std::max)(err, std::fabs(got[i] - want[i]));
		Check(err < 0.15, std::wstring(L"opens like the original: ") + comp + L" (max err " + std::to_wstring(err) + L" dB)");
	}
	// 움직이는 저음: 0.5초마다 치는 킥 + 번갈아 나는 82 · 62 Hz 를 넣고, 100 ms 마다 50 ms 씩의 크기 (dBFS). 샘플레이트가 달라도 같음
	auto moving = [&](const std::wstring& line, double fs) {
		Engine e;
		e.Build(Load(line), fs, 480);
		const int n = static_cast<int>(2 * fs), step = static_cast<int>(fs / 10);
		std::vector<float> y(static_cast<size_t>(n) * 2);
		for (int i = 0; i < n; i++)
		{
			const double t = i / fs, b = std::fmod(t, 0.5), w = 2 * 3.14159265358979;
			y[static_cast<size_t>(i) * 2] = y[static_cast<size_t>(i) * 2 + 1] = static_cast<float>(
				0.4 * std::sin(w * (50 * b + 1.8 * (1 - std::exp(-b / 0.03)))) * std::exp(-b / 0.14) + 0.1 * std::sin(w * (std::fmod(t, 1) < 0.5 ? 82 : 62) * t));
		}
		for (int i = 0; i < n; i += 480)
			e.Process(&y[static_cast<size_t>(i) * 2], 2, &y[static_cast<size_t>(i) * 2], 2, (std::min)(480, n - i));
		std::vector<double> db;
		for (int i = 0; i + step <= n; i += step)
		{
			double sum = 0;
			for (int k = i; k < i + step / 2; k++)
				sum += static_cast<double>(y[static_cast<size_t>(k) * 2]) * y[static_cast<size_t>(k) * 2];
			db.push_back(10 * std::log10(sum / (step / 2)));
		}
		return db;
	};
	for (const Real& c : {Real{L"Process 100 Bass -100 BassComp 30", {-5.57, -10.86, -12.14, -13.29, -14.29, -8.56, -10.56, -11.15, -12.19, -13.77, -8.84, -11.4, -12.35, -13.38, -14.32, -8.56, -10.56, -11.15, -12.19, -13.77}},
			 Real{L"Process 100 Bass -70 BassComp 60", {-6.17, -13.54, -17.1, -19.56, -21.1, -9.82, -13.8, -15.6, -17.55, -19.55, -9, -13.54, -17.1, -19.56, -21.1, -9.82, -13.8, -15.6, -17.55, -19.55}},
			 Real{L"Process 100 Bass 100 BassComp 30", {-9.13, -20.75, -18.56, -17.31, -17.22, -12.36, -21.07, -19.66, -18.87, -19.27, -11.81, -20.79, -18.81, -17.42, -17.26, -12.37, -21.08, -19.66, -18.87, -19.27}},
			 Real{L"Process 70 Bass 60 BassComp 60", {-12.34, -17.09, -20.51, -23.44, -24.31, -13.16, -17.43, -19.35, -21.52, -24.38, -12.24, -17.09, -20.51, -23.3, -24.32, -13.17, -17.43, -19.35, -21.52, -24.38}},
			 Real{L"Process 70 Split 1 Soft 60 Bass 50 BassComp 40", {-7.46, -10.6, -14.54, -17.6, -19.44, -8.06, -10.9, -12.86, -14.82, -16.99, -7.34, -10.6, -14.54, -17.43, -19.45, -8.06, -10.9, -12.86, -14.82, -16.99}}})
		for (double fs : {48000.0, 44100.0, 96000.0})
		{
			const auto got = moving(std::wstring(L"VitalDSP: Harmonics 1 MidHi 2800 ") + c.knobs, fs);
			double err = 0;
			for (size_t i = 0; i < c.db.size(); i++)
				err = (std::max)(err, std::fabs(got[i] - c.db[i]));
			Check(err < 0.3, std::wstring(L"moves like the original: ") + c.knobs + L" at " + std::to_wstring(static_cast<int>(fs)) + L" (max err " + std::to_wstring(err) + L" dB)");
		}
	// 배음: 원본에서 잰 2차 · 3차 (-14 dBFS 사인파, 나온 크기 dBFS). 나가는 소리에 늘 조금 + Process · Bass 만큼, Drive 는 나가는 소리가 커진 만큼만
	struct Warm { const wchar_t* knobs; double hz, second, third; };
	for (const Warm& c : {Warm{L"Process 100 Bass -60 Drive 4.375", 100, -55.1, -44.0},
			 Warm{L"Process 100 Bass -60 Drive 4.375", 500, -83.3, -86.4},
			 Warm{L"Process 100 Bass 80 Drive 4.375", 100, -54.2, -54.4},
			 Warm{L"Process 100 Bass 80 Drive 4.375", 1000, -81.4, -98.0},
			 Warm{L"Expander 100", 1000, -88.7, -129.2},
			 Warm{L"Process 100 Split 1 Soft 35 Bass 50", 200, -80.5, -82.7},
			 Warm{L"Process 0 Split 1 Soft 50 Bass 0", 200, -92.1, -128.8}})
	{
		auto o = SineOut(std::wstring(L"VitalDSP: Harmonics 1 MidHi 6000 ") + c.knobs, c.hz, std::pow(10.0, -14 / 20.0), {2 * c.hz, 3 * c.hz});
		Check(std::fabs(Db(o[0]) - c.second) < 0.3 && (c.third < -110 ? Db(o[1]) < -110 : std::fabs(Db(o[1]) - c.third) < 1.5), std::wstring(L"harmonics like the original: ") + c.knobs + L" at " +
			std::to_wstring(static_cast<int>(c.hz)) + L" Hz (" + std::to_wstring(Db(o[0])) + L", " + std::to_wstring(Db(o[1])) + L" dBFS)");
	}
	auto clean = SineOut(L"VitalDSP: Process 100 Bass -80 Expander 50", 3000, 0.2, {6000, 9000}), idle = SineOut(L"VitalDSP: Harmonics 1 Drive 5", 1000, 0.5, {0, 1000, 2000});
	Check(Db(clean[0]) < -110 && Db(clean[1]) < -110, L"no harmonics at 0");
	Check(std::fabs(idle[1] - 0.5) < 1e-6 && Db(idle[2]) < -110, L"nothing turned up = untouched, no harmonics");
	const std::wstring mid = L"VitalDSP: Process 100 Bass -100 Harmonics 1", both = mid + L" Expander 100";
	// 접혀 내려온 소리(에일리어싱): 11 kHz 의 3 · 4 · 5차가 들리는 대역으로 안 돌아옴. 샘플레이트마다
	const std::wstring all = both + L" LCFreq 3000 LCGain 100";
	for (double fs : {44100.0, 48000.0, 96000.0, 192000.0})
	{
		std::vector<double> fold;
		for (int h = 3; h <= 7; h++)
		{
			double f = std::fmod(11000.0 * h, fs);
			f = f > fs / 2 ? fs - f : f;
			if (f < 20000 && std::fabs(f - 11000) > 1 && 11000.0 * h > fs / 2)
				fold.push_back(f);
		}
		double top = 1e-9;
		for (double v : SineOut(all, 11000, 0.5, fold, 1, fs))
			top = (std::max)(top, v);
		Check(Db(top) < -75, L"no aliasing at " + std::to_wstring(static_cast<int>(fs)) + L" (" + std::to_wstring(Db(top)) + L" dBFS)");
	}
	// Stereo Expander: 가운데 소리는 그대로, 한쪽 소리는 반대쪽에 뒤집혀, 합(모노)은 그대로
	const std::wstring wide = L"VitalDSP: Process 0 Expander 100";
	Check(std::fabs(SineOut(wide, 1000, 0.2, {1000}, 1)[0] - 0.2) < 1e-6, L"expander keeps the centre");
	Check(std::fabs(SineOut(wide, 1000, 0.2, {1000}, -1)[0] / 0.2 - 2.24638) < 1e-5, L"expander widens the sides 2.25 times");
	Check(std::fabs(SineOut(wide, 1000, 0.2, {1000}, 0)[0] / 0.2 - 1.62319) < 1e-5, L"expander feeds the difference back");
	Engine one;
	one.Build(Load(L"Channel: L\nVitalDSP: Process 100 Bass -50 Expander 100 Harmonics 1 Split 1 Soft 50"), 48000, 480);
	std::vector<float> b(960, 0.1f);
	one.Process(b.data(), 2, b.data(), 2, 480);
	Check(b[1] == 0.1f && b[959] == 0.1f && b[958] != 0.1f, L"only the selected channel");
}

static void TestDither()
{
	wprintf(L"dither\n");
	Check(Load(L"Dither: Bits 16").ops.size() == 1 && Load(L"Dither: something").ops[0].kind == Op::Kind::Unsupported, L"Dither parses");
	for (const wchar_t* text : {L"Dither: Bits 16", L"Dither: Bits 16 HighPass"})
	{
		Engine e;
		e.Build(Load(text), 48000, 480);
		const double lsb = 1.0 / 32768;
		double sum = 0, sq = 0, off = 0, corr = 0;
		int n = 0;
		for (int k = 0; k < 400; k++)
		{
			std::vector<float> b(480 * 2);
			const float in = static_cast<float>(0.3 * lsb);   // 반올림만 하면 사라지는 크기
			for (auto& v : b)
				v = in;
			e.Process(b.data(), 2, b.data(), 2, 480);
			for (int i = 0; i < 480; i++)
			{
				const double q = b[i * 2] / lsb;
				off = (std::max)(off, std::fabs(q - std::round(q)));
				sum += q;
				sq += (q - 0.3) * (q - 0.3);
				corr += (q - 0.3) * (b[i * 2 + 1] / lsb - 0.3);
				n++;
			}
		}
		Check(off < 1e-6, std::wstring(text) + L": output sits on 16-bit steps");
		Check(std::fabs(sum / n - 0.3) < 0.02, std::wstring(text) + L": level below 1 LSB survives (mean " + std::to_wstring(sum / n) + L")");
		Check(std::fabs(sq / n - 0.25) < 0.02, std::wstring(text) + L": error power = TPDF (1/4 LSB^2, got " + std::to_wstring(sq / n) + L")");
		Check(std::fabs(corr / n) < 0.02, std::wstring(text) + L": left and right noise differ");
		std::vector<float> z(480 * 2, 0.0f);
		for (int k = 0; k < 60; k++)
		{
			std::fill(z.begin(), z.end(), 0.0f);
			e.Process(z.data(), 2, z.data(), 2, 480);
		}
		bool silent = true;
		for (float v : z)
			silent = silent && v == 0.0f;
		Check(silent, std::wstring(text) + L": digital silence stays silent");
	}
}

static void TestLimiter()
{
	wprintf(L"limiter\n");
	Check(Load(L"Limiter: Ceiling -0.1").ops.size() == 1 && Load(L"Limiter: on").errorCount() == 1 &&
		Load(L"Limiter: Ceiling 3").errorCount() == 1, L"Limiter parses");
	const double fs = 48000;
	const int look = static_cast<int>(std::lround(fs * Limiter::kLookMs / 1000));
	auto run = [&](const std::wstring& text, const std::vector<float>& x, int block) {
		Engine e;
		e.Build(Load(text), fs, 480);
		std::vector<float> y = x;
		for (size_t i = 0; i < y.size() / 2; i += static_cast<size_t>(block))
			e.Process(&y[i * 2], 2, &y[i * 2], 2, static_cast<int>((std::min)(static_cast<size_t>(block), y.size() / 2 - i)));
		return y;
	};
	std::mt19937 rng(7);
	std::uniform_real_distribution<float> u(-0.95f, 0.95f);
	std::vector<float> quiet(48000 * 2);
	for (auto& v : quiet)
		v = u(rng);
	std::vector<float> q = run(L"Limiter: Ceiling -0.1", quiet, 480);
	bool same = true;
	for (size_t i = static_cast<size_t>(look) * 2; i < q.size(); i++)
		same = same && q[i] == quiet[i - static_cast<size_t>(look) * 2];
	Check(same, L"under the ceiling: bit-exact, only delayed");
	// 크게 넘는 소리 (잡음 · 저음 · 한 샘플 튐) 도 천장을 안 넘음, 블록 길이와 상관없음
	std::vector<float> loud = quiet;
	for (size_t i = 0; i < loud.size() / 2; i++)
	{
		const double s = 2.5 * std::sin(2 * 3.14159265358979 * 60 * static_cast<double>(i) / fs) * (i > 20000 ? 0 : 1);
		loud[i * 2] = static_cast<float>(loud[i * 2] * 0.2 + s);
		loud[i * 2 + 1] = static_cast<float>(loud[i * 2 + 1] * 0.1);
	}
	loud[30000 * 2] = 40.0f;
	const double top = std::pow(10.0, -0.1 / 20);
	std::vector<float> a = run(L"Limiter: Ceiling -0.1", loud, 480), b = run(L"Limiter: Ceiling -0.1", loud, 37);
	float most = 0;
	for (float v : a)
		most = (std::max)(most, std::fabs(v));
	Check(most <= top + 1e-6 && most > top - 0.01, L"never above the ceiling (" + std::to_wstring(most) + L")");
	Check(a == b, L"block size does not matter");
	// 좌우 같은 만큼, 부드럽게 (한 샘플에 확 안 바뀜), 끝나면 원래 크기로
	double jump = 0, prev = 1, link = 0;
	for (size_t i = static_cast<size_t>(look); i < a.size() / 2; i++)
	{
		const float l = loud[(i - look) * 2], r = loud[(i - look) * 2 + 1];
		if (std::fabs(l) < 0.05f || std::fabs(r) < 0.02f)
			continue;
		const double gl = a[i * 2] / l, gr = a[i * 2 + 1] / r;
		link = (std::max)(link, std::fabs(gl - gr));
		jump = (std::max)(jump, std::fabs(gl - prev));
		prev = gl;
	}
	Check(link < 1e-4, L"both channels get the same gain (" + std::to_wstring(link) + L")");
	Check(jump < 0.2, L"gain moves smoothly (" + std::to_wstring(jump) + L")");
	const size_t end = a.size() - 2;
	Check(a[end] == loud[end - static_cast<size_t>(look) * 2] || std::fabs(a[end] / loud[end - static_cast<size_t>(look) * 2] - 1) < 0.06,   // 0.37초 뒤 (풀리는 시간 0.12초)
		L"recovers after the peak");
	// 앞에서 올린 것을 막음 · 디더와 같이 · 그래프 잴 때는 안 줄임
	std::vector<float> c = run(L"Preamp: 12 dB\nLimiter: Ceiling -0.1\nDither: Bits 16", quiet, 480);
	most = 0;
	for (float v : c)
		most = (std::max)(most, std::fabs(v));
	Check(most < 1.0f, L"12 dB boost stays below 0 dB, with dither too");
	Engine m;
	m.Build(Load(L"Preamp: 12 dB\nLimiter: Ceiling -0.1"), fs, 480);
	m.SetMeasuring(true);
	std::vector<float> imp(960, 0.0f);
	imp[0] = 1.0f;
	m.Process(imp.data(), 2, imp.data(), 2, 480);
	Check(std::fabs(imp[static_cast<size_t>(look) * 2] - 3.98107f) < 1e-3, L"measuring skips the limiter");
	// 무한대가 들어와도 다음 블록부터 다시 남
	Engine n;
	n.Build(Load(L"Limiter: Ceiling -0.1"), fs, 480);
	std::vector<float> bad(960, 0.5f);
	bad[100] = std::numeric_limits<float>::infinity();
	n.Process(bad.data(), 2, bad.data(), 2, 480);
	bool finite = true;
	for (float v : bad)
		finite = finite && v == 0.0f;
	std::vector<float> ok(960, 0.5f);
	n.Process(ok.data(), 2, ok.data(), 2, 480);
	Check(finite && ok[959] == 0.5f, L"recovers from infinity");
	// 5.1 도 모두 같이
	Context six = Surround71();
	Engine s;
	s.Build(Load(L"Limiter: Ceiling 0", six), fs, 480);
	std::vector<float> w(480 * 8, 0.1f);
	for (int i = 0; i < 480; i++)
		w[static_cast<size_t>(i) * 8 + 3] = 2.0f;
	s.Process(w.data(), 8, w.data(), 8, 480);
	Check(std::fabs(w[479 * 8 + 3] - 1.0f) < 1e-6 && std::fabs(w[479 * 8] - 0.05f) < 1e-6, L"all channels together on 7.1");
}

// DdkStem 흉내: 공유 메모리를 열어 정해진 스템을 써 줌 (보컬 = 들어온 것 × 0.5, 나머지 0)
struct FakeStems
{
	HANDLE map = nullptr;
	StemShm* s = nullptr;
	bool Open(const wchar_t* id)
	{
		for (const wchar_t* ns : {L"Global\\", L"Local\\"})
			if (!map)
				map = OpenFileMappingW(FILE_MAP_READ | FILE_MAP_WRITE, FALSE, (std::wstring(ns) + L"DDALKKAK_EQ_stem_" + id).c_str());
		s = map ? static_cast<StemShm*>(MapViewOfFile(map, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, sizeof(StemShm))) : nullptr;
		return s && s->magic.load() == kStemMagic;
	}
	void Ready(bool on) { s->helperTick.store(GetTickCount64()), s->ready.store(on ? 1 : 0); }
	void Fill(uint64_t behind)   // writePos - behind 까지
	{
		const uint64_t w = s->writePos.load();
		const uint64_t end = w > behind ? w - behind : 0;
		for (uint64_t i = end > 60000 ? end - 60000 : 0; i < end; i++)
			for (int c = 0; c < 2; c++)
				s->stem[6 + c][i & (kStemRing - 1)] = s->in[c][i & (kStemRing - 1)] * 0.5f;
		s->stemPos.store(end);
		s->stemGen.store(s->gen.load());
		s->helperTick.store(GetTickCount64());
	}
	~FakeStems()
	{
		if (s)
			UnmapViewOfFile(s);
		if (map)
			CloseHandle(map);
	}
};

static void TestStems()
{
	wprintf(L"[stems]\n");
	wchar_t tmp[MAX_PATH];
	GetTempPathW(MAX_PATH, tmp);
	const std::wstring dir = std::wstring(tmp) + L"ddk_stems";
	CreateDirectoryW(dir.c_str(), nullptr);
	const std::wstring cfg = dir + L"\\config.txt";
	auto write = [&](const char* gain, const char* delay) {
		FILE* f = nullptr;
		_wfopen_s(&f, (cfg + L".tmp").c_str(), L"wb");
		fprintf(f, "StemSplit: Delay %s\nCopy: L=L+-VOCL R=R+-VOCR\nChannel: VOCL VOCR\nPreamp: %s dB\nChannel: all\nCopy: L=L+VOCL R=R+VOCR\n",
			delay, gain);
		fclose(f);
		MoveFileExW((cfg + L".tmp").c_str(), cfg.c_str(), MOVEFILE_REPLACE_EXISTING);
	};
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", dir.c_str());
	Context ctx;
	ctx.deviceGuid = L"{57E1-TEST}";
	const int D = 4800;   // 100 ms
	uint64_t t = 0;
	auto in = [](uint64_t k, int c) { return static_cast<float>(std::sin(0.05 * static_cast<double>(k % 1000003)) * 0.4 + c * 0.1); };
	auto run = [&](EngineHost& h, FakeStems* fake, int blocks, std::vector<float>& out, uint64_t behind = 480) {
		out.clear();
		for (int b = 0; b < blocks; b++)
		{
			std::vector<float> x(480 * 2);
			for (int i = 0; i < 480; i++, t++)
				x[i * 2] = in(t, 0), x[i * 2 + 1] = in(t, 1);
			h.Process(x.data(), x.data(), 480);
			out.insert(out.end(), x.begin(), x.end());
			if (fake)
				fake->Fill(behind);
		}
	};
	// 끝에서 n 프레임이 '늦춘 원음 × g' 와 같은지 (delay 0 = 바로 나온 소리)
	auto matches = [&](const std::vector<float>& out, int n, int delay, double g) {
		const size_t total = out.size() / 2;
		double worst = 0;
		for (size_t i = total - static_cast<size_t>(n); i < total; i++)
			for (int c = 0; c < 2; c++)
				worst = (std::max)(worst, std::fabs(out[i * 2 + c] - in(t - total + i - delay, c) * g));
		return worst;
	};
	{   // 자동 노멀라이즈와 같이: 스템이 켜지면 스템 지연만 (0.1초를 더 안 늦춤), 크기는 늦춘 소리의 제자리에
		FILE* f = nullptr;
		_wfopen_s(&f, cfg.c_str(), L"wb");
		fprintf(f, "LevelMatch: On\nStemSplit: Delay 300\nCopy: L=L+-VOCL R=R+-VOCR\nChannel: VOCL VOCR\nPreamp: -200 dB\nChannel: all\nCopy: L=L+VOCL R=R+VOCR\n");
		fclose(f);
		EngineHost h;
		h.Start(ctx, 480, cfg);
		HANDLE map = nullptr;
		for (const wchar_t* ns : {L"Global\\", L"Local\\"})
			if (!map)
				map = OpenFileMappingW(FILE_MAP_WRITE, FALSE, (std::wstring(ns) + L"DDALKKAK_EQ_ctl_57e1-test_" + ctx.stage).c_str());
		auto* c = map ? static_cast<CtlShm*>(MapViewOfFile(map, FILE_MAP_WRITE, 0, 0, sizeof(CtlShm))) : nullptr;
		Check(c != nullptr, L"level control opens");
		if (c)
		{
			std::vector<float> out;
			run(h, nullptr, 40, out);
			Check(matches(out, 4800, 4800, 1) < 1e-7, L"level match alone: 0.1 s late");
			FakeStems fake;
			Check(fake.Open(L"57e1-test"), L"shared memory opens");
			fake.Ready(true);
			run(h, &fake, 80, out);
			Check(matches(out, 4800, 14400, 0.5) < 1e-6, L"with stems: only the stem delay");
			c->gainDb = -6.0206f, c->glideMs = 0, c->tick = GetTickCount64();
			run(h, &fake, 15, out);
			Check(matches(out, 480, 14400, 0.5) < 1e-6, L"the new level waits for its own sound");
			run(h, &fake, 60, out);
			Check(matches(out, 4800, 14400, 0.25) < 1e-5, L"then dry and stems both change");
			UnmapViewOfFile(c);
		}
		if (map)
			CloseHandle(map);
		h.Stop();
	}
	write("0", "6000");
	{   // 노래방: 6초 늦추고, 스템은 2초쯤만 늦게 옴
		EngineHost h;
		h.Start(ctx, 480, cfg);
		FakeStems fake;
		std::vector<float> out;
		Check(fake.Open(L"57e1-test"), L"shared memory opens (6 s)");
		fake.Ready(true);
		run(h, &fake, 670, out, 96000);
		Check(matches(out, 9600, 288000, 1) < 1e-6 && fake.s->missed.load() == 0, L"6 s late, stems line up");
		// 곡을 옮김: 늦춰 둔 옛 소리는 안 나오고, 옮긴 자리부터 다시
		auto loudest = [&](size_t from, size_t to) {
			double top = 0;
			for (size_t i = from * 2; i < to * 2; i++)
				top = (std::max)(top, static_cast<double>(std::fabs(out[i])));
			return top;
		};
		const uint64_t cut = fake.s->writePos.load() - 24000;   // 0.5초 전에 옮겼음을 이제 앎
		fake.s->hushTo.store(cut);
		fake.s->hushGen.store(fake.s->gen.load() + 1);
		run(h, &fake, 2, out, 96000);
		Check(matches(out, 960, 288000, 1) < 1e-6, L"hush: another stream's mark is ignored");
		fake.s->hushGen.store(fake.s->gen.load());
		const uint64_t began = fake.s->writePos.load();
		run(h, &fake, 640, out, 96000);
		const size_t back = static_cast<size_t>(cut + 288000 - began);
		Check(loudest(0, 480) > 0.1 && loudest(1000, back) < 1e-9, L"hush: the old sound fades out and stays away");
		Check(loudest(back, back + 960) > 0.1 && matches(out, 9600, 288000, 1) < 1e-6 && fake.s->missed.load() == 0, L"hush: the new place comes in on time");
		fake.s->hushTo.store(fake.s->writePos.load() + 480000);
		run(h, &fake, 20, out, 96000);
		Check(matches(out, 9600, 288000, 1) < 1e-6, L"hush: a mark past the sound received so far is ignored");
		h.Stop();
	}
	write("0", "100");
	{
		EngineHost h;
		h.Start(ctx, 480, cfg);
		std::vector<float> out;
		run(h, nullptr, 20, out);
		Check(matches(out, 9600, 0, 1) < 1e-7, L"without the helper: untouched, no delay");
		FakeStems fake;
		Check(fake.Open(L"57e1-test"), L"shared memory opens");
		fake.Ready(true);
		// 켜질 때: 바로 나오던 소리가 줄고, 늦춘 만큼 쉬었다가, 그 자리부터 이어짐 (두 번 나오거나 빠지는 곳 없음)
		const uint64_t at = t;
		run(h, &fake, 40, out);
		double gap = 0;
		for (int i = 1000; i < D; i++)
			gap = (std::max)(gap, static_cast<double>(std::fabs(out[static_cast<size_t>(i) * 2])));
		Check(gap < 1e-7, L"switching on: a short pause instead of a repeat");
		Check(std::fabs(out[(static_cast<size_t>(D) + 2000) * 2] - in(at + 2000, 0)) < 1e-6, L"then continues from the same place");
		Check(matches(out, 4800, D, 1) < 1e-6, L"0 dB on every stem = the original, delayed");
		Check(fake.s->active.load() == 1 && fake.s->delayFrames.load() == static_cast<uint32_t>(D), L"reports the delay");
		write("-200", "100");
		Check(h.WaitForReload(5000), L"reload");
		run(h, &fake, 1, out);
		double jump = 0;   // 바꾸는 동안에도 늦춘 원음의 0.5 ~ 1 배 사이 (비거나 튀지 않음)
		for (int i = 0; i < 480; i++)
		{
			const double ref = in(t - 480 + i - D, 0), o = out[static_cast<size_t>(i) * 2];
			jump = (std::max)(jump, (std::max)(std::fabs(o) - std::fabs(ref), std::fabs(ref) * 0.5 - std::fabs(o)));
		}
		run(h, &fake, 20, out);
		Check(matches(out, 4800, D, 0.5) < 1e-6, L"vocals off: half of this signal is removed");
		Check(jump < 1e-6, L"no dropout or jump on reload (" + std::to_wstring(jump) + L")");
		// 스템이 늦으면 그동안은 원음, 다시 오면 다시
		const uint64_t missed = fake.s->missed.load();
		run(h, &fake, 30, out, 9000);
		Check(matches(out, 2400, D, 1) < 1e-6 && fake.s->missed.load() > missed, L"late stems: the plain original, still delayed");
		run(h, &fake, 30, out);
		Check(matches(out, 2400, D, 0.5) < 1e-6, L"stems come back");
		write("-200", "200");
		Check(h.WaitForReload(5000), L"reload 2");
		run(h, &fake, 60, out);
		Check(matches(out, 4800, 9600, 0.5) < 1e-6, L"a new delay length takes over");
		// Auto: 듣는 중에는 예전 길이 그대로, 조용한 곳에서 그만큼 쉬고 이어짐 (빠지거나 겹치는 소리 없음)
		write("-200", "300 Auto");
		Check(h.WaitForReload(5000), L"reload 3");
		run(h, &fake, 60, out);
		Check(matches(out, 9600, 9600, 0.5) < 1e-6 && fake.s->delayFrames.load() == 9600u, L"auto: keeps the old delay while music plays");
		{
			std::vector<float> song, got;   // 소리 1초 · 조용히 0.3초 · 소리 2초
			for (int i = 0; i < 48000 * 33 / 10; i++)
				song.push_back(i >= 48000 && i < 48000 * 13 / 10 ? 0.0f : static_cast<float>(0.3 * std::sin(0.05 * i)));
			for (size_t b = 0; b + 480 <= song.size(); b += 480)
			{
				std::vector<float> x(960);
				for (size_t i = 0; i < 480; i++)
					x[i * 2] = x[i * 2 + 1] = song[b + i];
				h.Process(x.data(), x.data(), 480);
				for (size_t i = 0; i < 480; i++)
					got.push_back(x[i * 2]);
				fake.Fill(480);
			}
			double before = 0, after = 0, between = 0;
			for (size_t i = 12000; i < 48000; i++)
				before = (std::max)(before, static_cast<double>(std::fabs(got[i + 9600] - song[i] * 0.5f)));
			for (size_t i = 48000 + 9600; i < 48000 * 13 / 10 + 14400; i++)
				between = (std::max)(between, static_cast<double>(std::fabs(got[i])));
			for (size_t i = 48000 * 13 / 10; i < song.size() - 14400; i++)
				after = (std::max)(after, static_cast<double>(std::fabs(got[i + 14400] - song[i] * 0.5f)));
			Check(before < 1e-5 && between < 1e-6 && after < 1e-5 && fake.s->delayFrames.load() == 14400u,
				L"auto: grows in a quiet gap without losing anything (" + std::to_wstring(before) + L", " + std::to_wstring(between) + L", " + std::to_wstring(after) + L")");
		}
		t = 0;
		run(h, &fake, 60, out);
		write("-200", "200 Auto");   // 짧아지는 것은 늦춰 둔 소리까지 모두 조용할 때만
		Check(h.WaitForReload(5000), L"reload 4");
		run(h, &fake, 60, out);
		Check(matches(out, 4800, 14400, 0.5) < 1e-6, L"auto: never cuts music to get shorter");
		write("-200", "200");
		Check(h.WaitForReload(5000), L"reload 5");
		run(h, &fake, 60, out);
		Check(matches(out, 4800, 9600, 0.5) < 1e-6, L"fixed: changes at once");
		// 조용해지면 늦춰 둔 소리까지 다 나오고 끝
		std::vector<float> z(480 * 2);
		int blocks = 0;
		double last = 0;
		while (h.ProcessSilent(z.data(), 480) && blocks < 400)
		{
			fake.Fill(480);
			if (blocks == 18)
				last = std::fabs(z[1]);
			blocks++;
		}
		Check(last > 0.01 && blocks > 20 && blocks < 400, L"silence: the delayed part still plays out (" + std::to_wstring(blocks) + L" blocks)");
		t = 0;
		run(h, &fake, 40, out);
		Check(matches(out, 4800, 9600, 0.5) < 1e-6, L"and playback resumes");
		fake.Ready(false);
		run(h, nullptr, 10, out);
		Check(matches(out, 2400, 0, 1) < 1e-7 && fake.s->active.load() == 0, L"helper gone: back to the live sound");
		// 같은 장치에 엔진이 하나 더: 먼저 쓰던 쪽만
		fake.Ready(true);
		run(h, &fake, 40, out);
		EngineHost h2;
		h2.Start(ctx, 480, cfg);
		run(h2, nullptr, 10, out);
		Check(matches(out, 2400, 0, 1) < 1e-7, L"a second engine on the same device passes through");
		h2.Stop();
		h.Stop();
		Check(fake.s->owner.load() == 0, L"releases the slot");
		// 도우미가 먼저 준비돼 있으면 처음부터 늦춰서 (원음이 새지 않게)
		EngineHost h3;
		h3.Start(ctx, 480, cfg);
		fake.Ready(true);
		run(h3, &fake, 60, out);
		double leak = 0;
		for (int i = 0; i < 9600; i++)
			leak = (std::max)(leak, static_cast<double>(std::fabs(out[static_cast<size_t>(i) * 2])));
		Check(leak < 1e-7 && matches(out, 4800, 9600, 0.5) < 1e-6, L"a new stream starts delayed");
		h3.Stop();
	}
	OwnStatusDir();
	{
		Check(LoadConfigText(L"StemSplit: Delay 6000", L"t", L"", Context()).diagnostics.empty(), L"karaoke delay is allowed");
		Check(StemMaxFrames(48000) == 312000 && StemMaxFrames(192000) < kStemRing - 4096 && StemMaxFrames(192000) >= 422400, L"delay fits the ring");
		Program p = LoadConfigText(L"Preamp: -3 dB\nStemSplit: Delay 600\nStemSplit: Delay 5", L"t", L"", Context());
		Check(p.diagnostics.size() == 2 && p.errorCount() == 1, L"warns about processing before it, rejects a bad delay");
	}
	// 진짜 DdkStem 으로 (모델이 있을 때만): DDK_STEM_MODEL = 폴더, DDK_STEM_AUDIO = 48 kHz 스테레오 f32, DDK_STEM_SIX = 여섯 갈래
	wchar_t model[1024], audio[1024], exe[MAX_PATH];
	if (GetEnvironmentVariableW(L"DDK_STEM_MODEL", model, 1024) && GetEnvironmentVariableW(L"DDK_STEM_AUDIO", audio, 1024))
	{
		GetModuleFileNameW(nullptr, exe, MAX_PATH);
		std::wstring cmd = L"\"" + DirOf(exe) + L"\\DdkStem.exe\" run \"" + model + L"\" --devices 57e1-test" + (GetEnvironmentVariableW(L"DDK_STEM_SIX", nullptr, 0) ? L" --six" : L"");
		SECURITY_ATTRIBUTES sa = {sizeof(sa), nullptr, TRUE};
		HANDLE r = nullptr, w = nullptr;
		CreatePipe(&r, &w, &sa, 0);
		SetHandleInformation(w, HANDLE_FLAG_INHERIT, 0);
		STARTUPINFOW si = {sizeof(si)};
		si.dwFlags = STARTF_USESTDHANDLES;
		si.hStdInput = r, si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE), si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
		PROCESS_INFORMATION pi = {};
		CreateProcessW(nullptr, &cmd[0], nullptr, nullptr, TRUE, 0, nullptr, nullptr, &si, &pi);
		CloseHandle(r);
		write("0", "600");
		EngineHost h;
		h.Start(ctx, 480, cfg);
		FakeStems shm;
		Check(shm.Open(L"57e1-test"), L"shared memory");
		for (int i = 0; i < 600 && !shm.s->ready.load(); i++)
			Sleep(50);
		Check(shm.s->ready.load() != 0, L"DdkStem is ready");
		std::vector<float> x;
		FILE* f = nullptr;
		_wfopen_s(&f, audio, L"rb");
		x.resize(48000 * 2 * 30);
		x.resize(fread(x.data(), 4, x.size(), f) / 960 * 960);
		fclose(f);
		std::vector<float> y = x;
		LARGE_INTEGER q, a, n;
		QueryPerformanceFrequency(&q);
		QueryPerformanceCounter(&a);
		double voc = 0, all = 0;
		for (size_t b = 0; b < x.size() / 960; b++)
		{
			do
			{
				QueryPerformanceCounter(&n);
				if (n.QuadPart - a.QuadPart < static_cast<LONGLONG>(b) * q.QuadPart / 100)
					Sleep(1);
			} while (n.QuadPart - a.QuadPart < static_cast<LONGLONG>(b) * q.QuadPart / 100);
			h.Process(&y[b * 960], &y[b * 960], 480);
		}
		double worst = 0;
		for (size_t i = 48000 * 2; i + 28800 * 2 < x.size(); i++)
			worst = (std::max)(worst, static_cast<double>(std::fabs(y[i + 28800 * 2] - x[i])));
		for (uint32_t i = 10 * 48000; i < 25 * 48000; i++)
			voc += std::pow(shm.s->stem[6][i & (kStemRing - 1)], 2), all += std::pow(x[static_cast<size_t>(i & (kStemRing - 1)) * 2], 2);
		const double late = 100.0 * static_cast<double>(shm.s->missed.load()) / (static_cast<double>(x.size()) / 2);
		wprintf(L"  live: missed %.2f %%, vocal energy %.2f of the mix, stems %.2f s behind at the end\n", late, voc / all,
			static_cast<double>(shm.s->writePos.load() - shm.s->stemPos.load()) / 48000);
		Check(worst < 1e-6, L"flat stems stay the original (worst " + std::to_wstring(worst) + L")");
		Check(late < 1 && voc > 0, L"stems arrive in time");
		h.Stop();
		CloseHandle(w);   // 표준 입력이 닫히면 끝남
		Check(WaitForSingleObject(pi.hProcess, 5000) == WAIT_OBJECT_0, L"DdkStem exits with its parent");
		TerminateProcess(pi.hProcess, 9);
		CloseHandle(pi.hThread);
		CloseHandle(pi.hProcess);
	}
	DeleteFileW(cfg.c_str());
	DeleteFileW((dir + L"\\57e1-test_post-mix.txt").c_str());
	DeleteFileW((dir + L"\\57e1-test_post-mix_load.txt").c_str());
	RemoveDirectoryW(dir.c_str());
}

int wmain()
{
	SetConsoleOutputCP(CP_UTF8);
	_wsetlocale(LC_ALL, L".UTF8");
	OwnStatusDir();
	TestExpr();
	TestBiquad();
	TestConfig();
	TestEngine();
	TestConvolution();
	TestVst();
	TestHostLoad();
	TestHostMeter();
	TestSpectrum();
	TestBassHarmonics();
	TestTube();
	TestDeEsser();
	TestKeyShift();
	TestLevelMatch();
	TestLevelGuard();
	TestLoudness();
	TestVital();
	TestDither();
	TestLimiter();
	TestStems();
	wchar_t dir[1024];
	if (GetEnvironmentVariableW(L"DDK_PRESET_DIR", dir, 1024))
		TestCorpus(dir);
	wprintf(L"\n%d passed, %d failed\n", g_pass, g_fail);
	return g_fail ? 1 : 0;
}
