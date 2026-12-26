@echo off
rem DDALKKAK EQ engine build (x64). Outputs go to engine\out
setlocal
cd /d %~dp0
set "VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if not exist "%VCVARS%" set "VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
call "%VCVARS%" >nul || exit /b 1
rem same source -> same bytes (so the app does not ask for an engine update after every rebuild)
set LINK=/Brepro
if not exist out mkdir out
if not exist out\obj mkdir out\obj
set CFLAGS=/nologo /Brepro /O2 /EHsc /W4 /wd4324 /std:c++17 /utf-8 /Ithird_party\vst3 /DUNICODE /D_UNICODE /DNOMINMAX /D_CRT_SECURE_NO_WARNINGS /MT /Fo:out\obj\
set VST=vst\Plugin.cpp vst\PluginGuard.cpp vst\Vst2Host.cpp vst\Vst3Host.cpp vst\Vst3Iids.cpp third_party\vst3\pluginterfaces\base\funknown.cpp third_party\vst3\pluginterfaces\base\coreiids.cpp
set HOST=apo\EngineHost.cpp apo\StemLink.cpp
set CORE=core\Text.cpp core\Expr.cpp core\Biquad.cpp core\Config.cpp core\Engine.cpp core\Fft.cpp core\Convolver.cpp core\Loudness.cpp core\Vital.cpp core\Tube.cpp %VST%
cl %CFLAGS% /LD tests\TestPlugin.cpp vst\Vst3Iids.cpp third_party\vst3\pluginterfaces\base\funknown.cpp third_party\vst3\pluginterfaces\base\coreiids.cpp /Fe:out\DdkTestGain.vst3 /link ole32.lib || exit /b 1
cl %CFLAGS% /LD tests\TestPlugin2.cpp /Fe:out\DdkTestGain2.dll || exit /b 1
cl %CFLAGS% %CORE% %HOST% tests\EngineTests.cpp /Fe:out\EngineTests.exe /link advapi32.lib ole32.lib user32.lib || exit /b 1
cl %CFLAGS% /LD %CORE% %HOST% apo\DdkApo.cpp apo\AudioMediaType.cpp /Fe:out\DdalkkakEngine.dll /link /DEF:apo\DdkApo.def audiobaseprocessingobject.lib legacy_stdio_definitions.lib ole32.lib advapi32.lib user32.lib || exit /b 1
cl %CFLAGS% tests\ApoTests.cpp apo\AudioMediaType.cpp /Fe:out\ApoTests.exe /link ole32.lib advapi32.lib || exit /b 1
rem ASIO wrapper: GPL-3.0 (engine\asio\README.md)
cl %CFLAGS% /LD %CORE% %HOST% asio\DdkAsio.cpp /Fe:out\DdkAsio.dll /link /DEF:asio\DdkAsio.def ole32.lib advapi32.lib user32.lib || exit /b 1
cl %CFLAGS% %CORE% %HOST% asio\DdkAsio.cpp asio\AsioTests.cpp /Fe:out\AsioTests.exe /link ole32.lib advapi32.lib user32.lib || exit /b 1
cl %CFLAGS% setup\DdkSetup.cpp /Fe:out\DdkSetup.exe /link ole32.lib advapi32.lib || exit /b 1
cl %CFLAGS% tests\SetupTests.cpp /Fe:out\SetupTests.exe /link ole32.lib advapi32.lib || exit /b 1
cl %CFLAGS% tools\DdkCheck.cpp %CORE% /Fe:out\DdkCheck.exe /link advapi32.lib ole32.lib || exit /b 1
cl %CFLAGS% tools\DdkVst.cpp %VST% /Fe:out\DdkVst.exe /link ole32.lib user32.lib || exit /b 1
rem stem separation (GPU): ONNX Runtime + DirectML, loaded at run time from the same folder
cl %CFLAGS% /Ithird_party\onnxruntime\include tools\DdkStem.cpp core\Fft.cpp core\Text.cpp /Fe:out\DdkStem.exe /link dxgi.lib winmm.lib || exit /b 1
copy /y third_party\onnxruntime\bin\*.dll out\ >nul || exit /b 1
echo OK
