@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONIOENCODING=utf-8
if not exist .venv (
  python -m venv .venv || goto :err
)
set "PATH=%cd%\.venv\Scripts;%PATH%"
python -m pip install -q --upgrade pip
pip install -q -r requirements.txt pyinstaller || goto :err
echo [0/3] 엔진 (C++)
python engine\third_party\onnxruntime\get.py || goto :err
call engine\build.bat || goto :err
engine\out\EngineTests.exe || goto :err
engine\out\SetupTests.exe || goto :err
engine\out\ApoTests.exe engine\out\DdalkkakEngine.dll || goto :err
engine\out\AsioTests.exe engine\out\DdkAsio.dll || goto :err
echo [1/3] 테스트
python tests\test_core.py || goto :err
python tests\test_audio.py || goto :err
python tests\test_state.py || goto :err
python tests\test_ui_flow.py || goto :err
python tests\test_update.py || goto :err
python tests\test_mobile.py || goto :err
python tests\test_engine.py || goto :err
python tests\test_camilla.py || goto :err
python tests\test_chains.py || goto :err
python tests\test_vst_files.py || goto :err
python tests\test_spatial.py || goto :err
python tests\test_cpu_floor.py || goto :err
python tests\test_room.py || goto :err
python tests\test_lyrics.py || goto :err
python tests\test_llm.py || goto :err
python tests\test_stems.py || goto :err
python tests\test_karaoke.py || goto :err
python tests\test_diagnose.py || goto :err
python tests\test_ui_processor.py || goto :err
echo [2/3] 빌드
python -m PyInstaller --noconfirm --clean --windowed --name DDALKKAK_EQ --icon assets\ui\icon.ico ^
  --add-data "assets;assets" ^
  --collect-submodules winrt --exclude-module matplotlib --exclude-module tkinter ^
  main.py || goto :err
echo [3/3] 배포 파일 정리
rem 딸깍EQ 엔진 (전역 적용) — 앱이 프로그램 폴더\engine 에서 찾음
if not exist "dist\DDALKKAK_EQ\engine" mkdir "dist\DDALKKAK_EQ\engine"
copy /y "engine\out\DdkSetup.exe" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
copy /y "engine\out\DdalkkakEngine.dll" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
copy /y "engine\out\DdkAsio.dll" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
copy /y "engine\out\DdkCheck.exe" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
copy /y "engine\out\DdkVst.exe" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
rem 스템 분리 (GPU) — 모델 가중치는 앱이 처음 켤 때 받음
copy /y "engine\out\DdkStem.exe" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
copy /y "engine\out\onnxruntime.dll" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
copy /y "engine\out\DirectML.dll" "dist\DDALKKAK_EQ\engine\" >nul || goto :err
rem 안 쓰는 PortAudio (ASIO·32비트·ARM·맥) 빼기 — ASIO 판은 Steinberg SDK 라이선스가 따로 걸림
set PA=dist\DDALKKAK_EQ\_internal\_sounddevice_data\portaudio-binaries
del /q "%PA%\*asio*" "%PA%\libportaudio.dylib" "%PA%\libportaudio32bit.dll" "%PA%\libportaudioarm64.dll" 2>nul
rem 안내·라이선스 고지·가이드 그림
copy /y "release\*.txt" "dist\DDALKKAK_EQ\" >nul || goto :err
xcopy /e /i /y /q "release\licenses" "dist\DDALKKAK_EQ\licenses" >nul || goto :err
xcopy /i /y /q "docs\guide\*.png" "dist\DDALKKAK_EQ\가이드" >nul || goto :err
copy /y "LICENSE" "dist\DDALKKAK_EQ\LICENSE.txt" >nul || goto :err
copy /y "NOTICE.md" "dist\DDALKKAK_EQ\NOTICE.txt" >nul || goto :err
rem 설치 파일 (GitHub 릴리스에 올릴 파일 — 앱의 업데이트 기능이 이 파일을 받음). Inno Setup 6 필요
python tools\make_installer.py || goto :err
echo GitHub 릴리스(태그 v + app\core\paths.py 의 APP_VERSION)에 위의 setup 파일 하나만 올리면 돼요.
pause
goto :eof
:err
echo 빌드 중 오류가 났어요. 위 메시지를 확인해 주세요.
pause
