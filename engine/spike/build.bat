@echo off
rem Stage-0 spike APO build (x64). Output: engine\spike\out\DdalkkakSpikeApo.dll
setlocal
cd /d %~dp0
set "VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if not exist "%VCVARS%" set "VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
call "%VCVARS%" >nul || exit /b 1
if not exist out mkdir out
cl /nologo /LD /O2 /EHsc /W4 /std:c++17 /utf-8 /DUNICODE /D_UNICODE SpikeApo.cpp AudioMediaType.cpp /Foout\ /Feout\DdalkkakSpikeApo.dll /link /DEF:SpikeApo.def audiobaseprocessingobject.lib legacy_stdio_definitions.lib ole32.lib advapi32.lib || exit /b 1
cl /nologo /O2 /EHsc /W4 /std:c++17 /utf-8 /DUNICODE /D_UNICODE SpikeTest.cpp AudioMediaType.cpp /Foout\ /Feout\SpikeTest.exe /link ole32.lib || exit /b 1
cl /nologo /O2 /EHsc /W4 /std:c++17 /utf-8 /DUNICODE /D_UNICODE SpikeInstall.cpp /Foout\ /Feout\SpikeInstall.exe /link advapi32.lib || exit /b 1
cl /nologo /O2 /EHsc /W4 /std:c++17 /utf-8 /DUNICODE /D_UNICODE SpikeLoop.cpp /Foout\ /Feout\SpikeLoop.exe /link ole32.lib || exit /b 1
echo OK: %~dp0out\DdalkkakSpikeApo.dll
