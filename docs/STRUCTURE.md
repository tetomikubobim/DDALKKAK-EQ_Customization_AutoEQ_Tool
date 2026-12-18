# 코드 구조

어디를 고치려면 어느 파일을 열면 되는지. 파일마다 맨 위 설명(docstring · 주석)에 하는 일이 한두 줄로 적혀 있어요.

## 큰 그림

```
main.py              실행 시작 (시작 화면 · 한 번만 켜기 · 크래시 기록)
app/core/            계산과 파일 · 엔진 제어 (화면을 모름 → 시험에서 그대로 씀)
app/state.py         개인화 보정 창의 전체 상태 (화면과 분리)
app/audio/           앱 안에서 직접 트는 소리 (A/B 듣기 · 음량 맞춤)
app/ui/              PySide6 화면
engine/              자체 APO 엔진 (C++) — 앱은 설정 파일만 쓰고 엔진이 읽음
tests/               파이썬 시험 (가짜 Qt 로 화면 흐름까지)
tools/               개발할 때만 쓰는 도구 (설치 파일 · 안내 그림 · 기준값 만들기)
installer/           Inno Setup 스크립트
assets/              앱에 들어가는 그림 · 타겟 · 신호 · 모델
docs/                설명 · 폰 앱 기준값(mobile/)
release/             설치 파일과 같이 나가는 글 · 라이선스 고지
```

## 화면 → 속

| 화면 | 화면 파일 (`app/ui`) | 속 (`app/core`) |
|---|---|---|
| 메인 창 (장치 · 블록 · 그래프) | `processor_window.py` · `block_list.py` · `block_editors.py` · `graph_points.py` · `quick_panel.py` | `chains.py` (체인 ↔ 엔진 설정) · `apo_response.py` (그래프) · `engine_ctl.py` |
| Auto EQ · 측정 불러오기 | `autoeq_window.py` · `squig_dialog.py` · `capture_dialog.py` | `fitting.py` · `fr.py` · `targets.py` · `squig.py` · `digitize.py` |
| 개인화 보정 창 (4단계) | `main_window.py` · `tab_device.py` · `tab_calibration.py` · `tab_preference.py` · `tab_export.py` | `app/state.py` · `calibration.py` · `bandmatch.py` · `balance.py` · `export.py` · `profile.py` |
| AI EQ | `ai_eq_dialog.py` · `ai_settings.py` | `ai_eq.py` · `llm.py` · `secret_store.py` |
| DSP | `dsp_page.py` · `loudness_dialog.py` | `vital.py` · `spatial.py` · `volume.py` |
| 스템EQ | `stems_page.py` | `stems.py` (+ `engine/tools/DdkStem.cpp`) |
| 가사 | `lyrics_page.py` · `lyrics_view.py` · `lyrics_stage.py` · `lyrics_motion.py` · `lyrics_spectrum.py` · `lyrics_mini.py` | `lyrics*.py` · `now_playing.py` |
| 월페이퍼 | `wallpaper_page.py` · `backdrop.py` · `fold_handle.py` | `wallpapers.py` · `we_window.py` |
| 폰으로 보내기 | `phone_dialog.py` | `mobile.py` · `phone_link.py` · `phone_scope.py` · `adb.py` |
| 설정 · 진단 · 업데이트 | `settings_dialog.py` · `diagnose_dialog.py` · `updater.py` · `first_guide.py` | `diagnose.py` · `feedback.py` · `update.py` · `setup_backup.py` |
| 방 보정 (숨김) | `room_dialog.py` | `roomcorr.py` · `roommeas.py` · `speaker.py` |
| 공용 | `common.py` · `theme.py` · `tray.py` · `splash.py` · `main_gc.py` · `quiet_dialogs.py` | `paths.py` · `filters.py` · `ui_prefs.py` |

## 엔진 (`engine/`)

```
core/      계산: 설정 읽기(Config) · 바이쿼드 · 컨볼루션 · FFT · 리미터 · 라우드니스 · Vital DSP
apo/       Windows 오디오 서비스(audiodg) 안에서 도는 APO, 설정 파일 감시(EngineHost) · 미터 · 스템 연결
vst/       VST2 · VST3 호스트, 플러그인 보호(PluginGuard: 터져도 소리는 원음으로)
asio/      ASIO 감싸개 드라이버
setup/     설치 · 제거 (DdkSetup.exe)
tools/     DdkStem(스템 분리) · DdkCheck · DdkVst
tests/     엔진 시험 (EngineTests · ApoTests · SetupTests, 시험용 플러그인)
third_party/  VST3 · ASIO · ONNX Runtime 헤더
```

빌드: `cmd /c engine\build.bat` → `engine\out` (git 제외).

## 시험 · 빌드

```
.venv\Scripts\python.exe -X utf8 tests\test_<이름>.py     파이썬 시험 (파일 하나씩)
engine\out\EngineTests.exe · SetupTests.exe · AsioTests.exe
engine\out\ApoTests.exe engine\out\DdalkkakEngine.dll
build.bat                                                시험 → 배포본 → 설치 파일 (Inno Setup 6)
```

## 지킬 것

- `app/core` 는 Qt 를 모르게 둠 (시험이 화면 없이 돌아야 함).
- 색은 `app/ui/theme.py` 에서만 정함.
- 가비지 컬렉션은 화면 스레드에서만 (`app/ui/main_gc.py` 설명 참고).
- 파일마다 줄 끝(CRLF/LF)이 다르니 고칠 때 그대로 둠.
- 폰 앱과 같은 계산(밸런스 · 피팅 · 공간)을 바꾸면 `tools/make_mobile_golden.py` 로 기준값을 다시 만들고 폰 앱 시험도 돌림.
