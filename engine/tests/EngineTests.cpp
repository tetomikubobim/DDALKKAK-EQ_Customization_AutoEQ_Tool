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
#include <string>
#include <vector>

using namespace ddk;

static int g_fail = 0, g_pass = 0;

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
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", nullptr);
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
				Check(v->version == 2 && v->bandCount == kMeterBands && v->bandSeq > 0, L"meter carries the spectrum");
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
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", nullptr);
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
	const int n = 1 << 16;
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

static void TestVital()
{
	wprintf(L"vital dsp\n");
	Program p = Load(L"VitalDSP: Process 50 Bass -30 BassComp 10 MidHi 3500 LCFreq 8000 LCGain 15 Expander 20 Harmonics 5 Gain -2");
	Check(p.errorCount() == 0 && p.ops.size() == 1 && p.ops[0].vital.bass == -30 && p.ops[0].vital.gainDb == -2, L"VitalDSP parses");
	Check(Load(L"VitalDSP: Process abc").errorCount() == 1, L"VitalDSP bad number");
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
	// 매뉴얼의 응답 그래프 (Process 최대, Mid-Hi Tune 3.5 kHz): 가운데 · Soft 최대와 약하게 · Tight 최대와 약하게
	struct Curve { const wchar_t* bass; std::vector<std::pair<double, double>> pts; double tol; };
	for (const Curve& c : {Curve{L"0", {{20, 0}, {100, -2.8}, {300, -3}, {1000, -4.6}, {2000, -5.3}, {4000, -3.8}, {8000, 0}, {20000, 3.1}}, 1.2},
			 Curve{L"-100", {{20, 17.7}, {50, 20.7}, {70, 19.6}, {100, 17.2}, {200, 7.7}, {300, 1.9}, {1000, -4.2}}, 1.5},
			 Curve{L"-36", {{20, 5.8}, {50, 8.2}, {100, 3.1}, {200, -0.8}, {300, -2}, {500, -3.3}}, 1.8},
			 Curve{L"100", {{20, 7.5}, {50, 14}, {100, 10}, {200, 5.1}, {300, 3.1}, {500, 1.2}, {1000, -2.2}}, 1},
			 Curve{L"20", {{20, 0.7}, {50, 1.9}, {100, 2.7}, {200, 2.1}, {300, 1.5}, {500, 0}, {1000, -2.8}}, 1}})
	{
		std::vector<double> fs;
		for (auto& q : c.pts)
			fs.push_back(q.first);
		auto r = resp(std::wstring(L"VitalDSP: Process 100 MidHi 3500 Bass ") + c.bass, fs);
		double err = 0;
		for (size_t i = 0; i < fs.size(); i++)
			err = (std::max)(err, std::fabs(r[i] - c.pts[i].second));
		Check(err < c.tol, std::wstring(L"response matches the hardware manual, bass ") + c.bass + L" (max err " + std::to_wstring(err) + L" dB)");
	}
	// Mid-Hi Tune 을 끝까지 올리면 16 kHz 근처가 깊게 파임 (샘플레이트가 달라도)
	for (double fs : {44100.0, 48000.0, 96000.0, 192000.0})
	{
		Engine e;
		e.Build(Load(L"VitalDSP: Process 100 MidHi 22000"), fs, 480);
		e.SetMeasuring(true);
		auto r = ImpulseDb(e, {1000, 4000, 8000, 12000, 16000}, fs);
		const double want[] = {-4.8, -6.8, -8, -10.3, -13.9};
		double err = 0;
		for (int i = 0; i < 5; i++)
			err = (std::max)(err, std::fabs(r[static_cast<size_t>(i)] - want[i]));
		Check(err < 1.7, L"Mid-Hi Tune 22 kHz at " + std::to_wstring(static_cast<int>(fs)) + L" (max err " + std::to_wstring(err) + L" dB)");
	}
	// Mid-Hi Tune 끔: 저음만 남고 나머지는 원음 그대로, 중고역 배음도 없음
	worst = 0;
	for (double v : resp(L"VitalDSP: Process 100 MidHiOn 0 Harmonics 50", {20, 50, 200, 1000, 5000, 20000}))
		worst = (std::max)(worst, std::fabs(v));
	Check(worst < 1e-4, L"MidHiOn 0 = flat without bass");
	auto onlyBass = resp(L"VitalDSP: Process 100 MidHiOn 0 Bass -100", {50, 10000});
	Check(std::fabs(onlyBass[0] - 22) < 1.2 && std::fabs(onlyBass[1]) < 0.3, L"MidHiOn 0 keeps the bass (" + std::to_wstring(onlyBass[0]) + L" dB)");
	Check(Db(SineOut(L"VitalDSP: Process 100 MidHiOn 0 Harmonics 50", 3000, 0.2, {6000})[0]) < -110, L"MidHiOn 0 = no mid-hi harmonics");
	// Tight 를 조금만 돌려도, 강도를 올리는 중에도 50 Hz 근처가 푹 꺼지지 않음 (위상이 뒤집히는 구간)
	double dip = 100;
	for (const wchar_t* s : {L"Process 100 Bass 1", L"Process 1 Bass 100", L"Process 30 Bass 30", L"Process 60 Bass 10"})
		for (double v : resp(std::wstring(L"VitalDSP: ") + s, {20, 30, 40, 50, 60, 80, 100, 150, 250}))
			dip = (std::min)(dip, v);
	Check(dip > -5, L"tight bass never cancels (lowest " + std::to_wstring(dip) + L" dB)");
	// 저음 컴프레서: 큰 저음만 누르고 작은 소리 · 고음은 그대로
	const std::wstring bass = L"VitalDSP: Process 100 Bass -60 ";
	auto level = [&](const std::wstring& line, double hz, double amp) { return Db(SineOut(line, hz, amp, {hz})[0] / amp); };
	const double loud = level(bass, 50, 0.2) - level(bass + L"BassComp 80", 50, 0.2);
	const double quiet = level(bass, 50, 0.0005) - level(bass + L"BassComp 80", 50, 0.0005);
	const double high = level(bass, 8000, 0.2) - level(bass + L"BassComp 80", 8000, 0.2);
	Check(loud > 5 && std::fabs(quiet) < 0.1 && std::fabs(high) < 0.05, L"bass compressor (loud " + std::to_wstring(loud) + L", quiet " +
		std::to_wstring(quiet) + L", high " + std::to_wstring(high) + L")");
	// 배음: 0 이면 없음. Mid-Hi 쪽은 중고역에만, Stereo Expander 쪽은 저음에도. 짝수(2차)가 홀수(3차)보다 큼
	const std::wstring mid = L"VitalDSP: Process 100 Harmonics 50", both = mid + L" Expander 50";
	auto clean = SineOut(L"VitalDSP: Process 100 Expander 50", 3000, 0.2, {6000, 9000});
	Check(Db(clean[0]) < -110 && Db(clean[1]) < -110, L"no harmonics at 0");
	auto h3k = SineOut(mid, 3000, 0.2, {3000, 6000, 9000}), h60 = SineOut(mid, 60, 0.2, {60, 120});
	Check(Db(h3k[1] / h3k[0]) > -40 && h3k[1] > h3k[2], L"mid-hi tube adds even harmonics (" + std::to_wstring(Db(h3k[1] / h3k[0])) + L" dB)");
	Check(Db(h60[1] / h60[0]) < -80, L"mid-hi tube leaves the bass clean (" + std::to_wstring(Db(h60[1] / h60[0])) + L" dB)");
	auto e60 = SineOut(both, 60, 0.2, {60, 120, 180});
	Check(Db(e60[1] / e60[0]) > -45 && e60[1] > e60[2], L"expander tube adds bass harmonics (" + std::to_wstring(Db(e60[1] / e60[0])) + L" dB)");
	// 접혀 내려온 소리(에일리어싱): 11 kHz 의 3 · 4 · 5차가 들리는 대역으로 안 돌아옴. 샘플레이트마다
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
		for (double v : SineOut(both, 11000, 0.5, fold, 1, fs))
			top = (std::max)(top, v);
		Check(Db(top) < -75, L"no aliasing at " + std::to_wstring(static_cast<int>(fs)) + L" (" + std::to_wstring(Db(top)) + L" dBFS)");
	}
	// Stereo Expander: 가운데 소리는 그대로, 한쪽 소리는 반대쪽에 뒤집혀, 합(모노)은 그대로
	const std::wstring wide = L"VitalDSP: Process 0 Expander 100";
	Check(std::fabs(SineOut(wide, 1000, 0.2, {1000}, 1)[0] - 0.2) < 1e-6, L"expander keeps the centre");
	Check(std::fabs(SineOut(wide, 1000, 0.2, {1000}, -1)[0] - 0.4) < 1e-6, L"expander doubles the sides");
	Check(std::fabs(SineOut(wide, 1000, 0.2, {1000}, 0)[0] - 0.3) < 1e-6, L"expander feeds the difference back");
	Engine one;
	one.Build(Load(L"Channel: L\nVitalDSP: Process 100 Bass -50 Expander 100 Harmonics 50"), 48000, 480);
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
	SetEnvironmentVariableW(L"DDK_STATUS_DIR", nullptr);
	{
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
	TestExpr();
	TestBiquad();
	TestConfig();
	TestEngine();
	TestConvolution();
	TestVst();
	TestHostLoad();
	TestHostMeter();
	TestSpectrum();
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
