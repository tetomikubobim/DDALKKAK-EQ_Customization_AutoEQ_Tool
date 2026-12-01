@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist .venv (
  python -m venv .venv || goto :err
)
call .venv\Scripts\activate.bat
python -m pip install -q --upgrade pip
pip install -q -r requirements.txt pyinstaller || goto :err
echo [1/3] 테스트
python tests\test_core.py || goto :err
python tests\test_audio.py || goto :err
python tests\test_state.py || goto :err
python tests\test_ui_flow.py || goto :err
python tests\test_update.py || goto :err
python tests\test_mobile.py || goto :err
echo [2/3] 빌드
python -m PyInstaller --noconfirm --clean --windowed --name DDALKKAK_EQ --icon assets\ui\icon.ico ^
  --add-data "assets;assets" ^
  --exclude-module matplotlib --exclude-module tkinter ^
  main.py || goto :err
echo [3/3] 배포 파일 정리
rem 안 쓰는 PortAudio (ASIO·32비트·ARM·맥) 빼기 — ASIO 판은 Steinberg SDK 라이선스가 따로 걸림
set PA=dist\DDALKKAK_EQ\_internal\_sounddevice_data\portaudio-binaries
del /q "%PA%\*asio*" "%PA%\libportaudio.dylib" "%PA%\libportaudio32bit.dll" "%PA%\libportaudioarm64.dll" 2>nul
rem 안내·라이선스 고지·가이드 그림
copy /y "release\*.txt" "dist\DDALKKAK_EQ\" >nul || goto :err
xcopy /e /i /y /q "release\licenses" "dist\DDALKKAK_EQ\licenses" >nul || goto :err
xcopy /i /y /q "docs\guide\*.png" "dist\DDALKKAK_EQ\가이드" >nul || goto :err
copy /y "LICENSE" "dist\DDALKKAK_EQ\LICENSE.txt" >nul || goto :err
rem 배포 zip (GitHub 릴리스에 올릴 파일 — 업데이트 기능이 이 zip 을 받음)
python tools\make_release_zip.py || goto :err
echo 완료: dist\DDALKKAK_EQ\DDALKKAK_EQ.exe
echo GitHub 릴리스(태그 v + app\core\paths.py 의 APP_VERSION)에 dist\DDALKKAK_EQ_v*.zip 을 올리면 돼요.
pause
goto :eof
:err
echo 빌드 중 오류가 났어요. 위 메시지를 확인해 주세요.
pause
