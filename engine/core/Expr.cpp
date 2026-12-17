#include "Expr.h"

#include "Text.h"

#include <windows.h>

#include <cmath>
#include <cwctype>
#include <regex>
#include <stdexcept>

namespace ddk
{
std::wstring Value::ToString() const
{
	switch (type)
	{
	case Type::Num:
		return isInt ? FormatNumber(std::trunc(num)) : FormatNumber(num);
	case Type::Bool:
		return b ? L"true" : L"false";
	case Type::Str:
		return s;
	case Type::Arr:
	{
		std::wstring r = L"{";
		for (size_t i = 0; i < arr.size(); i++)
			r += (i ? L"," : L"") + arr[i].ToString();
		return r + L"}";
	}
	}
	return {};
}

bool Value::Truthy() const
{
	switch (type)
	{
	case Type::Num:
		return num != 0;
	case Type::Bool:
		return b;
	case Type::Str:
		return !s.empty();
	case Type::Arr:
		return !arr.empty();
	}
	return false;
}

namespace
{
struct ExprError : std::runtime_error
{
	std::wstring msg;
	explicit ExprError(std::wstring m) : std::runtime_error("expr"), msg(std::move(m)) {}
};

enum class Tok
{
	End,
	Num,
	Str,
	Ident,
	Op
};

struct Token
{
	Tok kind = Tok::End;
	std::wstring text;
	double num = 0;
	bool isInt = false;
};

class Lexer
{
public:
	explicit Lexer(const std::wstring& s) : s_(s) { Next(); }
	const Token& Peek() const { return cur_; }
	Token Take()
	{
		Token t = cur_;
		Next();
		return t;
	}
	bool IsOp(const wchar_t* op) const { return cur_.kind == Tok::Op && cur_.text == op; }
	bool IsWord(const wchar_t* w) const { return cur_.kind == Tok::Ident && cur_.text == w; }
	// "(int)" "(float)" 형 변환 미리 보기
	bool PeekCast(std::wstring& type)
	{
		if (!IsOp(L"("))
			return false;
		size_t p = pos_;
		while (p < s_.size() && iswspace(s_[p]))
			p++;
		size_t a = p;
		while (p < s_.size() && iswalpha(s_[p]))
			p++;
		std::wstring w = s_.substr(a, p - a);
		while (p < s_.size() && iswspace(s_[p]))
			p++;
		if ((w == L"int" || w == L"float") && p < s_.size() && s_[p] == L')')
		{
			type = w;
			pos_ = p + 1;
			Next();
			return true;
		}
		return false;
	}

private:
	void Next()
	{
		while (pos_ < s_.size() && iswspace(s_[pos_]))
			pos_++;
		cur_ = Token();
		if (pos_ >= s_.size())
			return;
		wchar_t c = s_[pos_];
		if (iswdigit(c) || (c == L'.' && pos_ + 1 < s_.size() && iswdigit(s_[pos_ + 1])))
		{
			size_t start = pos_;
			double v;
			size_t p = pos_;
			if (!ReadNumber(s_, p, v))
				throw ExprError(L"bad number");
			cur_.kind = Tok::Num;
			cur_.num = v;
			std::wstring txt = s_.substr(start, p - start);
			cur_.isInt = txt.find_first_of(L".eE") == std::wstring::npos;
			pos_ = p;
			return;
		}
		if (c == L'"')
		{
			std::wstring v;
			pos_++;
			while (pos_ < s_.size() && s_[pos_] != L'"')
			{
				if (s_[pos_] == L'\\' && pos_ + 1 < s_.size())
				{
					wchar_t n = s_[pos_ + 1];
					if (n == L'"' || n == L'\\')
					{
						v += n;
						pos_ += 2;
						continue;
					}
					if (n == L'n')
					{
						v += L'\n';
						pos_ += 2;
						continue;
					}
				}
				v += s_[pos_++];
			}
			if (pos_ >= s_.size())
				throw ExprError(L"unterminated string");
			pos_++;
			cur_.kind = Tok::Str;
			cur_.text = v;
			return;
		}
		if (iswalpha(c) || c == L'_')
		{
			size_t start = pos_;
			while (pos_ < s_.size() && (iswalnum(s_[pos_]) || s_[pos_] == L'_'))
				pos_++;
			cur_.kind = Tok::Ident;
			cur_.text = s_.substr(start, pos_ - start);
			return;
		}
		static const wchar_t* ops[] = {L"<<", L">>", L"==", L"!=", L"<=", L">=", L"+=", L"-=", L"*=", L"/=", L"&&",
			L"||", L"+", L"-", L"*", L"/", L"^", L"=", L"<", L">", L"&", L"|", L"?", L":", L"(", L")", L"{", L"}",
			L"[", L"]", L",", L";", L"!"};
		for (const wchar_t* op : ops)
		{
			size_t n = wcslen(op);
			if (s_.compare(pos_, n, op) == 0)
			{
				cur_.kind = Tok::Op;
				cur_.text = op;
				pos_ += n;
				return;
			}
		}
		throw ExprError(std::wstring(L"unexpected character '") + c + L"'");
	}

	const std::wstring& s_;
	size_t pos_ = 0;
	Token cur_;
};

// ---------- AST ----------
struct Node;
using NodeP = std::unique_ptr<Node>;
struct Node
{
	enum class K
	{
		Lit,
		Var,
		Assign,
		Ternary,
		Binary,
		Unary,
		Cast,
		Call,
		Array,
		Index,
		Seq
	} k;
	Value lit;
	std::wstring name;   // 변수·함수·연산자
	std::vector<NodeP> kids;
};

NodeP Make(Node::K k)
{
	auto n = std::make_unique<Node>();
	n->k = k;
	return n;
}

class Parser
{
public:
	explicit Parser(const std::wstring& s) : lx_(s) {}

	NodeP ParseAll()
	{
		auto seq = Make(Node::K::Seq);
		while (true)
		{
			if (lx_.Peek().kind == Tok::End)
				break;
			if (lx_.IsOp(L";"))
			{
				lx_.Take();
				continue;
			}
			seq->kids.push_back(Assign());
			if (lx_.Peek().kind != Tok::End && !lx_.IsOp(L";"))
				throw ExprError(L"unexpected '" + lx_.Peek().text + L"'");
		}
		return seq;
	}

private:
	NodeP Assign()
	{
		NodeP left = Ternary();
		if (lx_.Peek().kind == Tok::Op)
		{
			const std::wstring& t = lx_.Peek().text;
			if (t == L"=" || t == L"+=" || t == L"-=" || t == L"*=" || t == L"/=")
			{
				if (left->k != Node::K::Var)
					throw ExprError(L"assignment needs a variable on the left");
				std::wstring op = lx_.Take().text;
				auto n = Make(Node::K::Assign);
				n->name = op;
				n->kids.push_back(std::move(left));
				n->kids.push_back(Assign());
				return n;
			}
		}
		return left;
	}

	NodeP Ternary()
	{
		NodeP c = Or();
		if (lx_.IsOp(L"?"))
		{
			lx_.Take();
			auto n = Make(Node::K::Ternary);
			n->kids.push_back(std::move(c));
			n->kids.push_back(Assign());
			if (!lx_.IsOp(L":"))
				throw ExprError(L"expected ':'");
			lx_.Take();
			n->kids.push_back(Assign());
			return n;
		}
		return c;
	}

	NodeP Bin(NodeP l, const std::wstring& op, NodeP r)
	{
		auto n = Make(Node::K::Binary);
		n->name = op;
		n->kids.push_back(std::move(l));
		n->kids.push_back(std::move(r));
		return n;
	}

	NodeP Or()
	{
		NodeP l = And();
		while (lx_.IsWord(L"or") || lx_.IsWord(L"xor") || lx_.IsOp(L"||"))
		{
			std::wstring op = lx_.Take().text;
			l = Bin(std::move(l), op == L"||" ? L"or" : op, And());
		}
		return l;
	}
	NodeP And()
	{
		NodeP l = BitOr();
		while (lx_.IsWord(L"and") || lx_.IsOp(L"&&"))
		{
			lx_.Take();
			l = Bin(std::move(l), L"and", BitOr());
		}
		return l;
	}
	NodeP BitOr()
	{
		NodeP l = BitAnd();
		while (lx_.IsOp(L"|"))
		{
			lx_.Take();
			l = Bin(std::move(l), L"|", BitAnd());
		}
		return l;
	}
	NodeP BitAnd()
	{
		NodeP l = Equality();
		while (lx_.IsOp(L"&"))
		{
			lx_.Take();
			l = Bin(std::move(l), L"&", Equality());
		}
		return l;
	}
	NodeP Equality()
	{
		NodeP l = Relational();
		while (lx_.IsOp(L"==") || lx_.IsOp(L"!="))
		{
			std::wstring op = lx_.Take().text;
			l = Bin(std::move(l), op, Relational());
		}
		return l;
	}
	NodeP Relational()
	{
		NodeP l = Shift();
		while (lx_.IsOp(L"<") || lx_.IsOp(L">") || lx_.IsOp(L"<=") || lx_.IsOp(L">="))
		{
			std::wstring op = lx_.Take().text;
			l = Bin(std::move(l), op, Shift());
		}
		return l;
	}
	NodeP Shift()
	{
		NodeP l = Additive();
		while (lx_.IsOp(L"<<") || lx_.IsOp(L">>"))
		{
			std::wstring op = lx_.Take().text;
			l = Bin(std::move(l), op, Additive());
		}
		return l;
	}
	NodeP Additive()
	{
		NodeP l = Multiplicative();
		while (lx_.IsOp(L"+") || lx_.IsOp(L"-"))
		{
			std::wstring op = lx_.Take().text;
			l = Bin(std::move(l), op, Multiplicative());
		}
		return l;
	}
	NodeP Multiplicative()
	{
		NodeP l = Unary();
		while (lx_.IsOp(L"*") || lx_.IsOp(L"/"))
		{
			std::wstring op = lx_.Take().text;
			l = Bin(std::move(l), op, Unary());
		}
		return l;
	}
	NodeP Unary()
	{
		std::wstring cast;
		if (lx_.PeekCast(cast))
		{
			auto n = Make(Node::K::Cast);
			n->name = cast;
			n->kids.push_back(Unary());
			return n;
		}
		if (lx_.IsOp(L"-") || lx_.IsOp(L"+") || lx_.IsOp(L"!"))
		{
			std::wstring op = lx_.Take().text;
			auto n = Make(Node::K::Unary);
			n->name = op;
			n->kids.push_back(Unary());
			return n;
		}
		return Power();
	}
	NodeP Power()
	{
		NodeP base = Postfix();
		if (lx_.IsOp(L"^"))
		{
			lx_.Take();
			return Bin(std::move(base), L"^", Unary());   // 오른쪽 결합
		}
		return base;
	}
	NodeP Postfix()
	{
		NodeP n = Primary();
		while (lx_.IsOp(L"["))
		{
			lx_.Take();
			auto idx = Make(Node::K::Index);
			idx->kids.push_back(std::move(n));
			idx->kids.push_back(Assign());
			if (!lx_.IsOp(L"]"))
				throw ExprError(L"expected ']'");
			lx_.Take();
			n = std::move(idx);
		}
		return n;
	}
	NodeP Primary()
	{
		const Token& t = lx_.Peek();
		if (t.kind == Tok::Num)
		{
			Token tk = lx_.Take();
			auto n = Make(Node::K::Lit);
			n->lit = Value::Number(tk.num, tk.isInt);
			return n;
		}
		if (t.kind == Tok::Str)
		{
			auto n = Make(Node::K::Lit);
			n->lit = Value::String(lx_.Take().text);
			return n;
		}
		if (t.kind == Tok::Ident)
		{
			std::wstring name = lx_.Take().text;
			if (name == L"true" || name == L"false")
			{
				auto n = Make(Node::K::Lit);
				n->lit = Value::Boolean(name == L"true");
				return n;
			}
			if (lx_.IsOp(L"("))
			{
				lx_.Take();
				auto n = Make(Node::K::Call);
				n->name = name;
				if (!lx_.IsOp(L")"))
				{
					while (true)
					{
						n->kids.push_back(Assign());
						if (lx_.IsOp(L","))
						{
							lx_.Take();
							continue;
						}
						break;
					}
				}
				if (!lx_.IsOp(L")"))
					throw ExprError(L"expected ')' after arguments of " + name);
				lx_.Take();
				return n;
			}
			auto n = Make(Node::K::Var);
			n->name = name;
			return n;
		}
		if (lx_.IsOp(L"("))
		{
			lx_.Take();
			NodeP inner = Assign();
			if (!lx_.IsOp(L")"))
				throw ExprError(L"expected ')'");
			lx_.Take();
			return inner;
		}
		if (lx_.IsOp(L"{"))
		{
			lx_.Take();
			auto n = Make(Node::K::Array);
			if (!lx_.IsOp(L"}"))
			{
				while (true)
				{
					n->kids.push_back(Assign());
					if (lx_.IsOp(L","))
					{
						lx_.Take();
						continue;
					}
					break;
				}
			}
			if (!lx_.IsOp(L"}"))
				throw ExprError(L"expected '}'");
			lx_.Take();
			return n;
		}
		if (t.kind == Tok::End)
			throw ExprError(L"unexpected end of expression");
		throw ExprError(L"unexpected '" + t.text + L"'");
	}

	Lexer lx_;
};

// ---------- 계산 ----------
double Num(const Value& v, const wchar_t* what)
{
	if (v.type == Value::Type::Num)
		return v.num;
	if (v.type == Value::Type::Bool)
		return v.b ? 1.0 : 0.0;
	throw ExprError(std::wstring(L"number expected for ") + what);
}

long long Int(const Value& v, const wchar_t* what)
{
	return static_cast<long long>(std::trunc(Num(v, what)));
}

const std::wstring& Str(const Value& v, const wchar_t* what)
{
	if (v.type != Value::Type::Str)
		throw ExprError(std::wstring(L"string expected for ") + what);
	return v.s;
}

bool Equal(const Value& a, const Value& b)
{
	if (a.type == Value::Type::Str || b.type == Value::Type::Str)
		return a.type == b.type && a.s == b.s;
	if (a.type == Value::Type::Arr || b.type == Value::Type::Arr)
	{
		if (a.type != b.type || a.arr.size() != b.arr.size())
			return false;
		for (size_t i = 0; i < a.arr.size(); i++)
			if (!Equal(a.arr[i], b.arr[i]))
				return false;
		return true;
	}
	return Num(a, L"==") == Num(b, L"==");
}

HKEY RootKey(const std::wstring& name, std::wstring& rest)
{
	struct R
	{
		const wchar_t* n;
		HKEY k;
	} roots[] = {{L"HKEY_LOCAL_MACHINE", HKEY_LOCAL_MACHINE}, {L"HKLM", HKEY_LOCAL_MACHINE},
		{L"HKEY_CURRENT_USER", HKEY_CURRENT_USER}, {L"HKCU", HKEY_CURRENT_USER},
		{L"HKEY_CLASSES_ROOT", HKEY_CLASSES_ROOT}, {L"HKCR", HKEY_CLASSES_ROOT}, {L"HKEY_USERS", HKEY_USERS},
		{L"HKU", HKEY_USERS}, {L"HKEY_CURRENT_CONFIG", HKEY_CURRENT_CONFIG}};
	size_t p = name.find(L'\\');
	std::wstring head = Upper(p == std::wstring::npos ? name : name.substr(0, p));
	rest = p == std::wstring::npos ? std::wstring() : name.substr(p + 1);
	for (auto& r : roots)
		if (head == r.n)
			return r.k;
	throw ExprError(L"unknown registry root in " + name);
}

class Evaluator
{
public:
	explicit Evaluator(ExprContext& ctx) : ctx_(ctx) {}

	Value Eval(const Node& n)
	{
		switch (n.k)
		{
		case Node::K::Lit:
			return n.lit;
		case Node::K::Var:
		{
			auto it = ctx_.variables.find(n.name);
			if (it != ctx_.variables.end())
				return it->second;
			auto c = ctx_.constants.find(n.name);
			if (c != ctx_.constants.end())
				return c->second;
			if (n.name == L"pi")
				return Value::Number(3.14159265358979323846);
			if (n.name == L"e")
				return Value::Number(2.71828182845904523536);
			throw ExprError(L"unknown variable " + n.name);
		}
		case Node::K::Seq:
		{
			Value last;
			for (auto& k : n.kids)
				last = Eval(*k);
			return last;
		}
		case Node::K::Assign:
		{
			const std::wstring& var = n.kids[0]->name;
			if (ctx_.constants.count(var) || var == L"pi" || var == L"e")
				throw ExprError(L"cannot assign to constant " + var);
			Value rhs = Eval(*n.kids[1]);
			if (n.name != L"=")
			{
				Value cur = Eval(*n.kids[0]);
				std::wstring op = n.name.substr(0, 1);
				rhs = Binary(op, cur, rhs);
			}
			ctx_.variables[var] = rhs;
			return rhs;
		}
		case Node::K::Ternary:
			return Eval(*n.kids[0]).Truthy() ? Eval(*n.kids[1]) : Eval(*n.kids[2]);
		case Node::K::Binary:
		{
			if (n.name == L"and")
				return Value::Boolean(Eval(*n.kids[0]).Truthy() && Eval(*n.kids[1]).Truthy());
			if (n.name == L"or")
				return Value::Boolean(Eval(*n.kids[0]).Truthy() || Eval(*n.kids[1]).Truthy());
			return Binary(n.name, Eval(*n.kids[0]), Eval(*n.kids[1]));
		}
		case Node::K::Unary:
		{
			Value v = Eval(*n.kids[0]);
			if (n.name == L"!")
				return Value::Boolean(!v.Truthy());
			double x = Num(v, n.name.c_str());
			return Value::Number(n.name == L"-" ? -x : x, v.isInt);
		}
		case Node::K::Cast:
		{
			double x = Num(Eval(*n.kids[0]), L"cast");
			return n.name == L"int" ? Value::Number(std::trunc(x), true) : Value::Number(x, false);
		}
		case Node::K::Array:
		{
			Value r;
			r.type = Value::Type::Arr;
			for (auto& k : n.kids)
				r.arr.push_back(Eval(*k));
			return r;
		}
		case Node::K::Index:
		{
			Value a = Eval(*n.kids[0]);
			long long i = Int(Eval(*n.kids[1]), L"index");
			if (a.type != Value::Type::Arr)
				throw ExprError(L"index on a non-array");
			if (i < 0 || i >= static_cast<long long>(a.arr.size()))
				throw ExprError(L"index out of range");
			return a.arr[static_cast<size_t>(i)];
		}
		case Node::K::Call:
			return Call(n);
		}
		throw ExprError(L"bad node");
	}

private:
	Value Binary(const std::wstring& op, const Value& a, const Value& b)
	{
		if (op == L"+" && (a.type == Value::Type::Str || b.type == Value::Type::Str))
			return Value::String(a.ToString() + b.ToString());
		if (op == L"==")
			return Value::Boolean(Equal(a, b));
		if (op == L"!=")
			return Value::Boolean(!Equal(a, b));
		if (op == L"xor")
			return Value::Boolean(a.Truthy() != b.Truthy());
		if (a.type == Value::Type::Str && b.type == Value::Type::Str &&
			(op == L"<" || op == L">" || op == L"<=" || op == L">="))
		{
			int c = a.s.compare(b.s);
			return Value::Boolean(op == L"<" ? c < 0 : op == L">" ? c > 0 : op == L"<=" ? c <= 0 : c >= 0);
		}
		if (op == L"&" || op == L"|" || op == L"<<" || op == L">>")
		{
			long long x = Int(a, op.c_str()), y = Int(b, op.c_str());
			long long r = op == L"&" ? (x & y) : op == L"|" ? (x | y) : op == L"<<" ? (x << y) : (x >> y);
			return Value::Number(static_cast<double>(r), true);
		}
		double x = Num(a, op.c_str()), y = Num(b, op.c_str());
		bool ints = a.isInt && b.isInt;
		if (op == L"+")
			return Value::Number(x + y, ints);
		if (op == L"-")
			return Value::Number(x - y, ints);
		if (op == L"*")
			return Value::Number(x * y, ints);
		if (op == L"/")
			return Value::Number(x / y);
		if (op == L"^")
			return Value::Number(std::pow(x, y));
		if (op == L"<")
			return Value::Boolean(x < y);
		if (op == L">")
			return Value::Boolean(x > y);
		if (op == L"<=")
			return Value::Boolean(x <= y);
		if (op == L">=")
			return Value::Boolean(x >= y);
		throw ExprError(L"unknown operator " + op);
	}

	Value Call(const Node& n)
	{
		std::vector<Value> a;
		for (auto& k : n.kids)
			a.push_back(Eval(*k));
		const std::wstring& f = n.name;
		auto need = [&](size_t count) {
			if (a.size() != count)
				throw ExprError(f + L" takes " + std::to_wstring(count) + L" argument(s)");
		};
		struct M
		{
			const wchar_t* name;
			double (*fn)(double);
		} math[] = {{L"abs", std::fabs}, {L"sin", std::sin}, {L"cos", std::cos}, {L"tan", std::tan},
			{L"sinh", std::sinh}, {L"cosh", std::cosh}, {L"tanh", std::tanh}, {L"ln", std::log},
			{L"log", std::log10}, {L"log10", std::log10}, {L"exp", std::exp}, {L"sqrt", std::sqrt},
			{L"asin", std::asin}, {L"acos", std::acos}, {L"atan", std::atan}, {L"log2", std::log2}};
		for (auto& m : math)
			if (f == m.name)
			{
				need(1);
				return Value::Number(m.fn(Num(a[0], m.name)), f == L"abs" && a[0].isInt);
			}
		if (f == L"min" || f == L"max" || f == L"sum")
		{
			std::vector<double> xs;
			for (auto& v : a)
			{
				if (v.type == Value::Type::Arr)
					for (auto& e : v.arr)
						xs.push_back(Num(e, f.c_str()));
				else
					xs.push_back(Num(v, f.c_str()));
			}
			if (xs.empty())
				throw ExprError(f + L" needs arguments");
			double r = f == L"sum" ? 0 : xs[0];
			for (double x : xs)
				r = f == L"min" ? (std::min)(r, x) : f == L"max" ? (std::max)(r, x) : r + x;
			return Value::Number(r);
		}
		if (f == L"str2dbl")
		{
			need(1);
			double v = 0;
			size_t p = 0;
			ReadNumber(Str(a[0], L"str2dbl"), p, v);
			return Value::Number(v);
		}
		if (f == L"strlen")
		{
			need(1);
			return Value::Number(static_cast<double>(Str(a[0], L"strlen").size()), true);
		}
		if (f == L"tolower" || f == L"toupper")
		{
			need(1);
			return Value::String(f == L"tolower" ? Lower(Str(a[0], f.c_str())) : Upper(Str(a[0], f.c_str())));
		}
		if (f == L"sizeof")
		{
			need(1);
			if (a[0].type == Value::Type::Arr)
				return Value::Number(static_cast<double>(a[0].arr.size()), true);
			return Value::Number(1, true);
		}
		if (f == L"regexSearch")
		{
			need(2);
			std::wregex re(Str(a[0], L"regexSearch"));
			std::wsmatch m;
			Value r;
			r.type = Value::Type::Arr;
			const std::wstring& s = Str(a[1], L"regexSearch");
			if (std::regex_search(s, m, re))
				for (size_t i = 0; i < m.size(); i++)
					r.arr.push_back(Value::String(m[i].str()));
			return r;
		}
		if (f == L"regexReplace")
		{
			need(3);
			std::wregex re(Str(a[0], L"regexReplace"));
			return Value::String(std::regex_replace(Str(a[1], L"regexReplace"), re, Str(a[2], L"regexReplace")));
		}
		if (f == L"readRegString" || f == L"readRegDWORD")
		{
			need(2);
			std::wstring sub;
			HKEY root = RootKey(Str(a[0], f.c_str()), sub);
			ctx_.registryKeys.push_back(Str(a[0], f.c_str()));
			const std::wstring& valueName = Str(a[1], f.c_str());
			if (f == L"readRegDWORD")
			{
				DWORD v = 0, size = sizeof(v);
				if (RegGetValueW(root, sub.c_str(), valueName.c_str(), RRF_RT_REG_DWORD, nullptr, &v, &size) !=
					ERROR_SUCCESS)
					return Value::Number(0, true);
				return Value::Number(static_cast<double>(v), true);
			}
			DWORD size = 0;
			if (RegGetValueW(root, sub.c_str(), valueName.c_str(), RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ, nullptr,
					nullptr, &size) != ERROR_SUCCESS)
				return Value::String(L"");
			std::wstring v(size / sizeof(wchar_t) + 1, L'\0');
			RegGetValueW(root, sub.c_str(), valueName.c_str(), RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ, nullptr,
				v.data(), &size);
			v.resize(wcslen(v.c_str()));
			return Value::String(v);
		}
		throw ExprError(L"unknown function " + f);
	}

	ExprContext& ctx_;
};
}  // namespace

bool ExprContext::Evaluate(const std::wstring& text, Value& result, std::wstring& error)
{
	try
	{
		Parser p(text);
		NodeP root = p.ParseAll();
		Evaluator ev(*this);
		result = ev.Eval(*root);
		return true;
	}
	catch (const ExprError& e)
	{
		error = e.msg;
	}
	catch (const std::regex_error&)
	{
		error = L"invalid regular expression";
	}
	catch (const std::exception&)
	{
		error = L"expression error";
	}
	return false;
}

bool ExprContext::ExpandInline(const std::wstring& text, std::wstring& out, std::wstring& error)
{
	out.clear();
	size_t pos = 0;
	while (true)
	{
		size_t a = text.find(L'`', pos);
		if (a == std::wstring::npos)
		{
			out += text.substr(pos);
			return true;
		}
		size_t b = text.find(L'`', a + 1);
		if (b == std::wstring::npos)
		{
			error = L"unmatched backtick";
			return false;
		}
		out += text.substr(pos, a - pos);
		Value v;
		if (!Evaluate(text.substr(a + 1, b - a - 1), v, error))
			return false;
		out += v.ToString();
		pos = b + 1;
	}
}
// 감시용 (EngineHost): "HKLM\\SOFTWARE\\…" → 루트 + 하위 키. 모르는 루트면 false.
bool SplitRegistryKey(const std::wstring& name, HKEY& root, std::wstring& sub)
{
	try
	{
		root = RootKey(name, sub);
		return true;
	}
	catch (const ExprError&)
	{
		return false;
	}
}

}  // namespace ddk
