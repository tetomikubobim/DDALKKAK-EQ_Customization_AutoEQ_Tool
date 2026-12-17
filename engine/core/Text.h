// 문자열·파일 유틸리티 (엔진 공용)
#pragma once

#include <string>
#include <vector>

namespace ddk
{
std::wstring Trim(const std::wstring& s);
std::wstring Lower(const std::wstring& s);
std::wstring Upper(const std::wstring& s);
std::vector<std::wstring> SplitWs(const std::wstring& s);                       // 공백으로 나눔 (빈 조각 없음)
std::vector<std::wstring> Split(const std::wstring& s, wchar_t sep);            // sep 로 나눔 (빈 조각 포함)
bool StartsWith(const std::wstring& s, const std::wstring& prefix);
bool EndsWith(const std::wstring& s, const std::wstring& suffix);

// 로캘과 무관하게 숫자 읽기. 앞뒤 공백 허용, 전부 숫자가 아니면 false.
bool ParseNumber(const std::wstring& s, double& out);
// s 의 pos 부터 숫자를 읽고 pos 를 옮김 (부호·소수점·지수 허용)
bool ReadNumber(const std::wstring& s, size_t& pos, double& out);
std::wstring FormatNumber(double v);                                            // 짧고 정확하게 (정수면 소수점 없음)

std::string ToUtf8(const std::wstring& s);
std::wstring FromUtf8(const std::string& s);

// 파일을 텍스트로: UTF-8(BOM 유무) → 아니면 시스템 ANSI. 실패하면 false.
bool ReadTextFile(const std::wstring& path, std::wstring& out);
std::vector<std::wstring> SplitLines(const std::wstring& text);

std::wstring ExpandEnv(const std::wstring& s);                                  // %USERPROFILE% 등
std::wstring Unquote(const std::wstring& s);
std::wstring DirOf(const std::wstring& path);
bool IsAbsolutePath(const std::wstring& path);
std::wstring ResolvePath(const std::wstring& baseDir, const std::wstring& path); // 따옴표·환경변수·상대경로 처리
bool IsNetworkPath(const std::wstring& path);                                   // \\server\share, \\.\ 등 (열지 않음)
}  // namespace ddk
