// 설정 파일의 식 (Eval:, If:, 백틱 인라인 식) 계산기.
#pragma once

#include <map>
#include <memory>
#include <string>
#include <vector>

namespace ddk
{
struct Value
{
	enum class Type
	{
		Num,
		Bool,
		Str,
		Arr
	};
	Type type = Type::Num;
	double num = 0;
	bool isInt = false;     // 소수점 없는 숫자 (int) — 표시·비트 연산용
	bool b = false;
	std::wstring s;
	std::vector<Value> arr;

	static Value Number(double v, bool asInt = false)
	{
		Value r;
		r.num = v;
		r.isInt = asInt;
		return r;
	}
	static Value Boolean(bool v)
	{
		Value r;
		r.type = Type::Bool;
		r.b = v;
		return r;
	}
	static Value String(const std::wstring& v)
	{
		Value r;
		r.type = Type::Str;
		r.s = v;
		return r;
	}
	std::wstring ToString() const;     // 인라인 식에 넣을 글자
	bool Truthy() const;
};

class ExprContext
{
public:
	std::map<std::wstring, Value> constants;   // sampleRate, deviceName …
	std::map<std::wstring, Value> variables;   // Eval 로 만든 변수
	std::vector<std::wstring> registryKeys;    // readReg* 가 읽은 키 (바뀌면 다시 읽어야 함)

	// 식 계산. 실패하면 false + error.
	bool Evaluate(const std::wstring& text, Value& result, std::wstring& error);
	// 문자열 안의 `식` 을 모두 값으로 바꿈.
	bool ExpandInline(const std::wstring& text, std::wstring& out, std::wstring& error);
};
}  // namespace ddk
