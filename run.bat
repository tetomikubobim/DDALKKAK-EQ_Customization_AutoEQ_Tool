@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist .venv (
  python -m venv .venv || goto :err
)
call .venv\Scripts\activate.bat
python -m pip install -q --upgrade pip
pip install -q -r requirements.txt || goto :err
python main.py
if errorlevel 1 (
  echo.
  echo 프로그램이 오류로 종료됐어요. 위 메시지나 %APPDATA%\DDALKKAK_EQ\crash.log, fault.log 를 확인해 주세요.
  pause
)
goto :eof
:err
echo 실행 준비 중 오류가 났어요. Python 3.10 이상이 설치돼 있는지 확인해 주세요.
pause
