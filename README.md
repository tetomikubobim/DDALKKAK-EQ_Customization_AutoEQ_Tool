# DDALKKAK EQ - 딸깍EQ

[한국어](#한국어) · [English](#english) · [Releases](https://github.com/tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool/releases) · [안드로이드 앱 (연관 프로젝트)](https://github.com/tetomikubobim/DDALKKAK-EQ-Mobile)


<img width="1919" height="1029" alt="스크린샷 2026-12-01 115617" src="https://github.com/user-attachments/assets/3836ba56-6202-46ac-be71-a4b636e9bd87" />


## 한국어

### 세 줄 요약

1. 기존 오토EQ보다 보정 로직을 개선했고 거기에 개인화+취향 조정 기능도 추가함
2. 추가로 유저가 원하면 직접 타겟을 수정하는 것도 가능
3. 필터값을 내보내는 프로그램이라 EqualizerAPO 등 PEQ 적용 가능한 프로그램이 필요

### 기존 EQ 툴들의 문제점

1. 타겟에 따른 과보정(건드리는 주파수 대역을 넓게 잡거나, 딥을 필요 이상으로 메꾸려 하거나) → 필요 이상으로 더 깎이는 초고역이나 과해지는 저음 등의 문제 발생
2. 중고역대 이상에서의 좌우 편차 미보정
3. HATS와 내 귀에서 나타나는 공진 위치가 다름
4. 원하는 타겟을 선택하는 것만 되고 거기서 더 양념을 치는 게 귀찮음
5. 내 귀에서의 플랫과 타겟을 만든 HATS에서의 플랫이 다름 → 더욱이 보통 음악 하나를 틀고 EQ 전과 후를 비교하다 보니 명확한 A/B가 어려움

→ 이는 본래 유저가 사인 스윕 같은 것을 돌려 가며 직접 보정해야 하지만, 그 부분을 보다 쉽게, 그리고 더 정확하게 만듦

### 딸깍EQ의 차별점

1. Squiglink의 AutoEQ와 달리 기본 상태로도 뾰족한 딥이나 롤오프 등에 대한 과보정을 방지
2. 좌우 편차 보정 가능
3. 사인 스윕 재생(4k~13k)을 통해 실제 피크 발생 위치를 조정(만약 위치가 다를 시 보정 위치를 옮기고, 필요 이상으로 깎인 곳은 되돌릴 수 있음)
4. 션 올리브의 2025 하만 타겟 연구로 나온 프리셋을 바탕으로 타겟에 원하는 양념 가능(저음이나 고음을 범위 내에서 더 늘리거나 줄이거나)
5. ★ 개인화 과정을 통한 보정 필터의 커스텀 가능. 정확히는 기준 대역(1k)과 고역대(3.5k, 6k, 8k...) 노이즈를 평균적인 귀라면 같은 크기로 들리도록(측정 장비의 DF와 등청감 곡선 기준) 맞춰 번갈아 재생함. 사용자가 어느 쪽이 더 큰지 고르면, 그 차이(= 평균 귀와 내 귀의 차이)만큼 보정 필터를 수정함. 이로 인해 5128에서 나타나는 고역대의 과장 등을 실질적으로 보정 가능.★
6. 유저가 마우스로 타겟을 직접 수정할 수 있음
7. 스크린샷으로 타겟을 불러오기 가능(x축y축 단위까지 전부, 타겟대비 보정값이 아닌 RAW 데이터를 한쪽 채널만 보이게 캡쳐)
8. 다른 이어폰을 타겟으로 불러와 모사 가능(이 경우 개인화는 빼는 걸 추천 — 좌우 매칭은 그대로 적용)

### 기본 사용법 (간략하게)

0. Releases에서 zip을 받아 압축을 풀고 DDALKKAK_EQ.exe 실행
1. 원하는 타겟을 고른 다음(기본으로 되어 있는 타겟 그대로 두는 거 추천) 프로그램 내에서 squig.link 라이브러리를 검색하거나 측정 파일(txt/csv/jpg/png)을 직접 첨부해서 리시버의 측정치를 업로드 → 자동 보정 적용
2. (선택 과정) 착용 상태 확인과 사인 스윕으로 고역 피크 위치를 확인, 좌우 채널의 보정도 가능
3. 좁은 대역의 노이즈 크기 비교 A/B 테스트를 통한 고역대, 초고역대의 개인화
4. 실제 음원이나 내장 합성음으로 후보를 바꿔 들으며 저역과 고역의 취향 보정
5. 필터 파일(.txt)을 내보내서 EqualizerAPO 등에 적용

### 가이드 이미지

![화면 구성](docs/guide/01_화면구성.png)
![기기 보정](docs/guide/02_기기보정.png)
![Squiglink 검색](docs/guide/03_Squiglink검색.png)
![타겟 다듬기](docs/guide/04_타겟다듬기.png)
![개인화](docs/guide/05_개인화.png)
![취향](docs/guide/06_취향.png)
![내보내기](docs/guide/07_내보내기.png)
![그래프 캡처](docs/guide/08_그래프캡처.png)

### 타겟

| 타겟 | 정의 (5128 DF 대비) | 평균 대비 |
|---|---|---|
| Harman 2025 MoA Average (청취자 36명 평균) | 저음 +5.6 / 고음 -1.8 | — |
| C1 저음 조금 적게·고음 조금 어둡게 (36%) | 저음 +4.2 / 고음 -3.4 | -1.4 / -1.6 |
| C2 저음 적게·고음 밝게 (31%) | 저음 +2.0 / 고음 0 | -3.6 / +1.8 |
| C3 저음 많이·고음 밝게 (16.5%) | 저음 +8.6 / 고음 0 | +3.0 / +1.8 |
| C4 저음 많이·고음 어둡게 (16.5%) | 저음 +9.0 / 고음 -4.8 | +3.4 / -3.0 |
| 5128 DF | DF + 틸트 -1 dB/oct (Warm DF, 조절 가능) | — |

- 기본 타겟: 이어폰 = Harman 2025 MoA Average, 헤드폰 = 5128 DF(틸트 -1)
- 그래프의 회색 띠 = 연구에서 청취자들이 고른 범위 (저음 +2~+9 / 고음 -5~+2, 참고용 · 5128 에서만 표시)
- GRAS·711 장비는 Harman IE 2019v2 / OE 2018 타겟 (각 장비 DF 도 들어 있음 — 개인화 크기 예측용)

### 알아 둘 점

- Harman 2025 연구는 **이어폰** 대상이라 헤드폰에서 MoA·C1~C4는 참고용
- 측정치와 타겟은 같은 측정 장비 기준이어야 함 (5128 측정엔 5128 타겟)
- MP3는 16kHz 위가 잘려 있어 초고역 비교엔 내장 신호 추천
- 처음 실행 때 SmartScreen 경고가 뜨면 '추가 정보' → '실행'
- 새 버전은 프로그램 위쪽 '업데이트 확인' 버튼으로 받음 (프로필·설정은 그대로)
- 자세한 동작 설명: 맨 아래 [상세 설명](#상세-설명-한국어)

### 라이선스

- 코드: [MIT](LICENSE)
- 함께 배포하는 오픈소스(Qt/PySide6 LGPL 등) 고지와 데이터 출처: [release/라이선스_고지.txt](release/라이선스_고지.txt), [release/읽어주세요.txt](release/읽어주세요.txt)
- Harman·Squiglink·EqualizerAPO와 관련 없는 개인 프로젝트

Special thanks to Dr. Sean Olive and Squiglink

---

## English

### TL;DR

1. Improved correction logic over existing AutoEQ tools, plus personalization and preference tuning
2. You can also edit the target yourself if you want
3. It exports filter values, so you need a program that can apply PEQ, such as EqualizerAPO

### Problems with existing EQ tools

1. Over-correction toward the target (touching too wide a frequency range, or filling dips more than needed) → over-cut upper treble, exaggerated bass, etc.
2. Left/right channel imbalance above the upper midrange is not corrected
3. Resonance positions differ between the HATS and your own ear
4. You can only pick a target; adding your own seasoning on top is a hassle
5. "Flat" at your ear differs from "flat" at the HATS the target was made on → and comparing before/after EQ with a single song makes a clear A/B difficult

→ Normally users have to fix this themselves by running sine sweeps and so on; DDALKKAK EQ makes it easier and more accurate.

### What makes DDALKKAK EQ different

1. Unlike Squiglink's AutoEQ, it prevents over-correction of sharp dips, roll-offs, etc. even with default settings
2. Left/right imbalance correction
3. Sine sweep playback (4k–13k) to locate where peaks actually occur in your ear (if the position differs, the correction is moved there, and places cut more than needed can be restored)
4. Season the target with presets from Dr. Sean Olive's 2025 Harman target research (more or less bass/treble within the studied range)
5. ★ Customizable correction filters through a personalization process. Specifically, it alternates noise between a reference band (1k) and high frequencies (3.5k, 6k, 8k, …), level-matched so that an average ear would hear them equally loud (based on the measurement rig's DF and equal-loudness contours). You pick which one sounds louder, and the correction filters are adjusted by that difference (= the difference between an average ear and yours). This effectively corrects things like the treble exaggeration seen on the 5128.★
6. You can edit the target directly with the mouse
7. Load a graph screenshot (with the x/y axis labels visible; capture the raw measurement, not a target-compensated one, with only one channel shown)
8. Use another IEM as the target to emulate it (leaving personalization out is recommended in this case — left/right matching still applies)

### Basic usage (short)

0. Download the zip from Releases, extract it, and run DDALKKAK_EQ.exe
1. Pick a target (keeping the default is recommended), then search the squig.link library inside the app or attach a measurement file (txt/csv/jpg/png) to load your headphone/IEM measurement → automatic correction is applied
2. (Optional) Check the fit/seal and find treble peak positions with the sine sweep; left/right channel balance can also be corrected
3. Personalize the treble and upper treble with narrow-band noise loudness A/B tests
4. Tune bass and treble to taste with A/B tests on real music or the built-in synthetic mix
5. Export the filter file (.txt) and apply it in EqualizerAPO or similar

### Targets

| Target | Definition (relative to 5128 DF) | Relative to average |
|---|---|---|
| Harman 2025 MoA Average (mean of 36 listeners) | Bass +5.6 / Treble -1.8 | — |
| C1 slightly less bass · slightly darker treble (36%) | Bass +4.2 / Treble -3.4 | -1.4 / -1.6 |
| C2 less bass · brighter treble (31%) | Bass +2.0 / Treble 0 | -3.6 / +1.8 |
| C3 more bass · brighter treble (16.5%) | Bass +8.6 / Treble 0 | +3.0 / +1.8 |
| C4 more bass · darker treble (16.5%) | Bass +9.0 / Treble -4.8 | +3.4 / -3.0 |
| 5128 DF | DF + tilt -1 dB/oct (Warm DF, adjustable) | — |

- Default target: IEMs = Harman 2025 MoA Average, headphones = 5128 DF (tilt -1)
- The gray band on the graph = the range listeners chose in the study (bass +2 to +9 / treble -5 to +2, for reference)
- GRAS and 711 rigs use the Harman IE 2019v2 / OE 2018 targets (each rig's DF is included too, for the personalization loudness prediction)

### Good to know

- The Harman 2025 study covered **in-ear** headphones only, so MoA/C1–C4 are for reference on over-ear headphones
- The measurement and the target must be from the same rig (5128 measurement → 5128 target)
- MP3 cuts everything above 16 kHz, so use the built-in signals for upper-treble comparisons
- If Windows SmartScreen warns on first launch: "More info" → "Run anyway"
- Get new versions with the "업데이트 확인" (Check for updates) button at the top of the app (profiles and settings are kept)
- The UI is in Korean. Detailed technical notes (Korean): [상세 설명](#상세-설명-한국어) at the bottom

### License

- Code: [MIT](LICENSE)
- Notices for bundled open-source components (Qt/PySide6 LGPL, etc.) and data sources: [release/라이선스_고지.txt](release/라이선스_고지.txt), [release/읽어주세요.txt](release/읽어주세요.txt)
- A personal project, not affiliated with Harman, Squiglink, or EqualizerAPO

Special thanks to Dr. Sean Olive and Squiglink

---

## 상세 설명 (한국어)

<details>
<summary>▶ 눌러서 펼치기 — 보정 구조·개인화·업데이트·빌드 등 자세한 동작 설명</summary>

내 귀 맞춤 EQ

측정치로 기기를 타겟에 맞추고(1), 대역 노이즈 크기 비교로 내 귀의 고역 차이를 잡고(2),
내 음악으로 저음·고음을 A/B 해서 프리셋(MoA·C1~C4)을 고른 뒤(3), EqualizerAPO용 txt로 내보내는(4) 윈도우 프로그램.

## 받기 (사용자)
- [Releases](https://github.com/tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool/releases) 에서 `DDALKKAK_EQ_v<버전>.zip` 을 받아 풀고 `DDALKKAK_EQ.exe` 실행 (Windows 10/11 64비트, 설치 없음)
- 처음 실행 때 SmartScreen 경고가 뜨면 '추가 정보' → '실행' (서명 안 된 개인 제작 프로그램)
- 자세한 사용법은 zip 안의 `읽어주세요.txt` 와 `가이드\` 그림

## 업데이트
- 시작하고 몇 초 뒤 GitHub 최신 릴리스를 조용히 확인 → 새 버전이면 상단 버튼이 **'⬆ vX 업데이트'** 로 바뀌고 한 번 물어봄. '아니요'면 그 버전은 시작할 때 다시 묻지 않음
- 상단 **'업데이트 확인'** 버튼: 언제든 확인 → 받기(받는 동안 계속 사용 가능, 진행률 표시) → 다 받으면 '지금 다시 시작해서 바꿀까요?'
- 교체는 새 버전 exe 가 함: 지금 프로그램이 닫히길 기다렸다가 프로그램 폴더에 복사하고 다시 실행 (옛 파일은 `*.old` 로 옮겨 두고 실패하면 되돌림). 프로필·설정(`%APPDATA%\DDALKKAK_EQ`)은 그대로
- 받는 파일은 이 저장소의 `releases/download/` 주소만, https·인증서 검증, zip 안 경로 검사(폴더 밖 경로 거부)·exe 존재 확인
- 개발용(`run.bat`)이나 쓰기 권한 없는 폴더(Program Files 등)에서는 자동 교체 대신 릴리스 페이지를 열어 줌
- 자동 확인 끄기: `%APPDATA%\DDALKKAK_EQ\update.json` 에 `"auto": false`

## 릴리스 만들기 (개발자)
1. `app\core\paths.py` 의 `APP_VERSION` 을 올림 (예: `1.1.0`)
2. `build.bat` → 테스트 · 빌드 · 배포 파일 정리 · `dist\DDALKKAK_EQ_v1.1.0.zip` 생성
3. GitHub → Releases → *Draft a new release* → 태그 **`v1.1.0`** (APP_VERSION 앞에 v) → 그 zip 을 첨부 → 바뀐 점을 본문에 → Publish
   - 본문 앞부분이 업데이트 알림 창에 그대로 보임. 프리릴리스·초안은 알림에 안 잡힘

## 실행 (개발)

| 목적 | 방법 |
|---|---|
| 바로 실행 (개발용) | `run.bat` 더블클릭 → 가상환경 만들고 라이브러리 설치 후 실행 |
| exe 만들기 | `build.bat` 더블클릭 → `dist\DDALKKAK_EQ\DDALKKAK_EQ.exe` |

- Python 3.10 이상 필요 (python.org 설치 시 "Add to PATH" 체크)
- 배포는 `dist\DDALKKAK_EQ` 폴더를 통째로 압축 (onedir 방식, 약 250MB · zip 약 100MB)
  - `build.bat` 이 `release\` 의 읽어주세요·라이선스 고지·`licenses\` 와 `docs\guide` 그림(→ `가이드\`)을 같이 넣고, 안 쓰는 PortAudio(ASIO·32비트·ARM·맥)를 뺌

## 사용 순서

1. **EQ (기기 보정)** — Squiglink 이퀄라이저와 같은 배치
   - 왼쪽: 기기 종류·측정 장비 / 업로드(FR·타겟) / 파라메트릭 EQ 표(사용·타입·주파수·게인·Q, + − 정렬 비활성화 EQ저장 — 줄을 눌러 고른 필터를 '− 빼기'로 뺌(고른 줄 없으면 꺼짐), '+ 추가'한 필터는 꺼진 채로 들어와서 값을 맞춘 뒤 '사용'을 체크) / AutoEQ 설정
   - **FR 업로드**: 한 창에서 Squiglink 검색과 PC 파일 선택('PC에서 파일 선택…')을 같이 함. 모든 Squiglink 사이트(`squig.link/squigsites.json` 의 DB 전부, 약 150곳 · 측정 4만여 개)에서 기기 이름이나 공유 링크로 검색해 L/R 측정을 바로 불러옴
     - **그래프 캡처(png/jpg)** 도 'PC에서 파일 선택'으로 넣을 수 있음: 격자선으로 주파수 축(로그 패턴)·dB 간격을 자동으로 찾고, 선 색을 골라 따라가서 측정치로 바꿈. 원본 위에 읽어 낸 선을 겹쳐 보여 주고, dB 격자 한 칸 크기는 그래프 전체 범위로 추정해 기본값으로 넣음(숫자가 두 칸마다 붙은 그래프가 있어서 확인 필요). 자동 인식이 안 되면 세로 격자선 두 개를 클릭해 맞춤(가장 가까운 격자선에 붙음). x축(Hz)·y축(dB) 숫자와 격자선이 보이게, 보정(compensation)을 끈 원래 FR 그래프를 캡처할 것. 좌우(L/R)는 한 채널만 또는 평균만 보이게 캡처할 것(색이 비슷하면 구분이 어려워서 선은 하나만 고름). 밝은 배경뿐 아니라 squig 어두운 배경·hangout 갈색 배경 그래프도 읽음
   - **타겟 업로드**: 같은 창에서 PC 의 타겟 txt 를 넣거나, Squiglink 에서 다른 기기의 측정을 골라 **타겟으로 삼기**(L/R 평균, 1kHz = 0dB 로 타겟 폴더에 저장하고 바로 그 타겟으로 바꿈)
     - 업로드한 타겟은 오른쪽 **'내 타겟' 드롭다운** 하나에 모임(몇 개든 한 줄). 고르면 그 타겟으로 바뀌고, '삭제'로 파일을 지움(지금 쓰는 타겟이면 기본 타겟으로)
     - 어떤 사이트를 쓸지는 앱이 정하지 않음 — 전부 검색되고, 지금 장비·종류와 다르면 **주황색 + 주의 문구**(불러올 때 한 번 더 확인). 헤드폰이면 헤드폰 측정, 5128 이면 5128 측정을 고를 것
     - 장비는 사이트 DB 종류가 "5128" 일 때만 5128 로 표시, 나머지는 '표시 없음'(대부분 711 계열 — 사이트 설명에서 확인). 같은 등급의 결과 안에서는 지금 장비·종류와 맞는 측정이 먼저 나옴(숨기지는 않음)
     - 목록은 `%APPDATA%\DDALKKAK_EQ\squiglink` 에 하루 저장, '목록 새로 받기'로 다시. 받은 측정도 같은 곳에 남아 프로필에 출처와 함께 기록
     - 측정 파일 직접 받기를 막아 둔 사이트(예: Hangout.Audio, HTTP 403)는 우회하지 않고 '직접 받기 막힘'으로 표시 → 사이트에서 txt 를 받아 'PC에서 파일 선택'
     - 인증서 검증은 항상 켬 (OS 인증서로 안 되면 certifi 묶음으로 한 번 더)
   - 그래프 아래 **세로 범위**: 40 / 50(기본값) / 60 dB. 모든 그래프에 같이 적용되고 다음 실행에도 유지(`%APPDATA%\DDALKKAK_EQ\settings.json`)
   - 오른쪽: 그래프(측정치 = 검은 선) / 뉴트럴·선호도 타겟 버튼 / 선호도 조정(틸트·저음·고음·이어 게인, 선택한 타겟 기준 0에서 시작) / 조정값 제거
   - 뉴트럴 타겟에서 틸트와 저음·고음을 같이 쓰면 "기울기가 두 번" 경고
   - **그래프 점 편집**: 더블클릭 또는 우클릭 → '여기에 점 추가'로 타겟 선 위에 점, 끌어서 타겟을 바꿈 (우클릭 → 점 삭제 / 모두 지우기, '점 편집 리셋' 버튼)
     - 고무줄 방식: 점끼리는 로그 주파수에서 PCHIP 기울기 3차 곡선으로 바로 이어지고(사이 구간이 같이 움직임), 맨 바깥 점 너머는 반코사인 꼬리로 0 까지 꺾임 없이 돌아옴. 꼬리 폭은 1옥타브에서 시작해 높이가 크면 기울기 5 dB/oct 이하가 되게 넓어지되 최대 1.5옥타브 (초고역 점 하나가 고역 전체를 끌고 가지 않게, 약 4.8dB 넘게 올리면 기울기가 커짐). 점 높이는 타겟 대비 dB 라 틸트·저음·고음을 바꿔도 모양 유지
     - 높이는 타겟 대비 **내리는 쪽 -12dB 까지만** (올리는 쪽 +15dB). 끄는 중 끝에 걸리면 '한계' 표시. 그래프의 '취향 범위' 띠는 DF 기준 고정이라 점을 끌어도 안 움직임
     - Ctrl+Z 되돌리기 / Ctrl+Y·Ctrl+Shift+Z 다시 하기 (점 추가·끌기·삭제·리셋 한 번이 한 칸, 우클릭 메뉴에도 있음). 타겟을 바꾸면 기록은 지움
     - 끄는 동안은 타겟 선만 바뀌고 EQ 는 그대로. **AutoEQ 버튼을 눌러야** 기기 보정 타겟(기준 + 틸트 + 점)에 반영됨. 틸트 변경 등 자동 재보정은 이미 적용된 점만 씀
     - 타겟(장비·종류·타겟 버튼)을 바꾸면 점은 지움 (점이 있으면 한 번 물어봄). 취향 탭 프리셋도 DF 기준이라 시작할 때 점을 지움. 프로필에 저장됨(적용된 점 + 편집 중인 점)
2. **개인화** — 내 귀가 측정 더미(5128)와 다른 고역 + 좌우 밸런스. 고역은 대역 노이즈 **크기 비교**
   - **착용 주의** 문구(이어폰/헤드폰별) — 화면 위 + 처음 시작할 때 한 번
   - **씰 확인**: ① 60Hz 모노 노이즈가 한쪽으로 쏠리는지(한쪽 누설 — 새는 쪽 반대로 쏠림) ② 60Hz vs 500Hz 크기 비교, 작으면 +6dB 로 다시(양쪽 누설 ≥ 6dB). **경고만**, EQ 에는 안 넣음
   - **스윕으로 피크 위치 조정하기 (선택)**: 4k → 13k 사인 스윕을 **3번**(한 번 약 15.5초, 0.11옥타브/초, 사이 1.5초 쉼 → 약 50초). 평균 귀라면 고르게 들리게 음량을 미리 맞춘 소리라 튀는 곳 = 내 공진
     - '튀어요'(Space) · '꺼져요'(N). 누른 위치에서 반응 지연 0.3초(≈0.03옥타브)를 빼고, **3번 중 2번 이상 같은 곳(±0.15옥타브)을 누른 것만** 인정 · 위치는 중앙값 (우발적인 한 번은 버림). 진행 중 '2/3회차' 표시 (예전 왕복 방식은 방향이 바뀌어 헷갈려서 바꿈)
     - 찾은 곳으로 6k·8k·10k 단계 중심을 옮김 (±0.4옥타브 안, 단계끼리 0.2옥타브 이상). 단계 수는 그대로, 옮긴 단계는 값을 다시 맞춤
     - 골(꺼지는 곳)은 표시만 — IEM 8~10k 골은 삽입 깊이 따라 움직여서 채우면 위험
     - 옮긴 뒤 원래 측정 피크 자리에 AutoEQ 컷이 남으면(예: 측정 8.2k → 내 귀 7k, 8.2k 컷이 내 귀에선 필요 이상 → 딥) **'AutoEQ 컷 되돌리기'** 단계가 생김. 조건: 옮긴 피크에서 0.4옥타브 안의 -2dB 넘는 AutoEQ PK(4k~13k), 그 컷 0.15옥타브 안에 피크 단계가 없음. 여러 개면 가장 많이 깎는 것 하나
     - 대역을 4k~13k 로 둔 이유: 옮길 단계가 이 안에 있고(10k 단계는 12~13k 공진까지 따라감), 2~4k 는 기준 오차가 커서 거짓 표시가 늘어남. 그 위 초고역은 셸프로 러프하게
   - **여러 바퀴 (기본 3바퀴, 1~5 설정 — 다음 실행 때도 기억)**: 한 바퀴 돈 뒤 다시 착용(팁 재삽입 / 헤드폰 다시 쓰기)하고 한 번 더, 두 번째부터는 앞 바퀴 결과(평균)를 가운데로 두 계단이 위·아래 2dB 에서 출발 — 정답 근처라 금방 끝남 (시뮬레이션: 단계당 비교 6.1 → 4.6번, 정확도 같음). 1바퀴 값을 그대로 들려주고 '비슷해요'로 넘기는 방식은 베끼기 쉬워서 안 씀. 결과 = 평균. 3바퀴면 혼자 튀는 한 번(중앙값에서 가장 먼 것)을 빼고 나머지가 2dB 안이면 그 평균. 그래도 2dB 넘게 다르면 **불확실**(목록에 ?) — 방향이 다르면 0(건드리지 않음), 같은 방향이면 가장 작은 쪽. 바퀴 사이에 'N바퀴로 끝내기 (검수로)' 가능
   - **갈린 단계만 한 바퀴 더**: 설정한 바퀴를 다 돌았는데 불확실한 단계(6k·8k 처럼 착용 깊이에 민감한 대역)가 있으면 그 단계만 한 바퀴 더 (다시 착용, 최대 5바퀴). '여기까지로 끝내기'로 그만둘 수 있음
   - **위·아래 두 계단**: 한 단계 안에서 예측값 +2 / -2dB 에서 출발하는 계단 두 개(2dB 간격)를 무작위로 번갈아 묻고 둘의 평균을 그 바퀴 값으로 — 시작점 쏠림·실수 한 번의 영향이 줄어듦 (시뮬레이션: 비교 수 약 1.5배, 오차 약 20% 감소)
   - **순서 무작위 + 높낮이로 답하기**: 비교마다 기준·테스트 순서를 섞음 (이어 들으면 순서만으로 한쪽을 더 크게 듣는 '시간 순서 오차'가 바퀴 평균에서 상쇄). 기준이 늘 더 낮은 소리라 버튼은 '낮은 소리가 더 커요 / 높은 소리가 더 커요' — 순서를 몰라도 됨 (반복 재생이라 '앞/뒤'는 원래 애매했음)
   - **소리 모양**: 한쪽 = 0.15초 노이즈 3번(통통통, 사이 0.06초), 두 소리 사이 0.35초, 쌍과 쌍 사이 0.85초 — 짧게 끊으면 크기 판단이 쉽고 귀가 적응해 작게 느끼는 것도 줄어듦, 한 쌍이 분명히 묶여 들림
   - **비교가 바뀔 때**: 이전 소리는 25ms 동안 줄이며 끝내고, 0.4초 쉰 뒤 새 쌍을 처음부터 (예전엔 답하는 순간 소리가 중간에 끊기고 새 쌍이 바로 붙어서 이어지는 것처럼 들렸음)
   - **초고역만 순서 고정 + '앞/뒤'로 답하기**: 8k 기준 vs 12.5k 는 둘 다 너무 높아 음높이 구분이 잘 안 됨 → 기준이 늘 앞, 버튼은 '앞 소리(기준)가 더 커요 / 뒤 소리가 더 커요'. 러프하게 맞추는 단계라 순서 쏠림 영향은 작음. 작게 들려서 두 소리 다 6dB 크게 (예측도 같은 레벨로 계산)
   - **검수**: 바퀴를 다 돌면 이번에 맞춘 단계를 하나씩 (이전보다 0.5dB 안 바뀐 단계는 들어도 구분이 어려워 '✔ 자동 유지'), 값이 적용된 상태의 비교 소리(앞·뒤가 같은 크기면 잘 맞음)로 확인 → '✔ 비슷해요 — 유지' / '✖ 폐기'(이번에 맞추기 전 값으로, 처음이면 0) / '⟳ 이 단계 다시 하기'(그 단계만 1바퀴부터 설정한 바퀴 수만큼, 바퀴 사이엔 다시 착용 → 새 값으로 같은 단계를 다시 검수) / '↶ 이전 검수 다시 하기'(직전 단계의 유지·폐기를 취소하고 그 단계 검수로, 폐기한 값도 돌아옴). 버튼마다 툴팁에 자세한 설명. 끝난 단계를 '⟳ 이 단계 다시 하기'로 하면 그 단계만 1바퀴부터 하고 그 단계만 검수
   - 버튼은 한 줄에, 지금 할 수 있는 것만 보임 (비교 중: 고르기·확정·건너뛰기·되돌리기·다시 하기 / 바퀴 사이: 다음 바퀴·끝내기 / 검수: 유지·폐기·이 단계 다시 하기·이전 검수 다시 하기·다시 듣기). '이전 단계'는 뺌 (목록에서 단계를 누르면 됨)
   - **결과 비교표**: 끝나면 단계마다 바퀴별 값 · 바퀴 편차(±, 2dB 넘게 흩어지면 주황) · 합친 값(어떤 규칙으로) · 검수 결과 · 이전 → 지금 적용 값 · **이 단계 효과**(이 단계 필터만으로 그 주파수가 바뀐 양) · **합친 소리 (이웃 단계 포함)**(개인화 필터를 다 합친 곡선의 이전 대비 차이를 단계 중심 주파수에서 읽음). 이웃 단계가 1dB 넘게 번졌으면 '(고역 피크 8kHz 영향)'처럼 표시 — 예: 'AutoEQ 컷 되돌리기 7.5k'로 올려도 바로 옆 8k 를 깎은 게 번져 합친 소리는 내려갈 수 있음를 보여주고, '▼ 낮아진 곳 / ▲ 올라간 곳'을 dB 로 요약 (요약엔 0.3dB 넘게 바뀐 곳만). 바퀴별 결과·검수 결과·이전 값은 **프로필에 저장**돼서 불러오면 표가 다시 보임 (개인화 초기화하면 같이 지움)
   - **좌우 밸런스**: 모노 노이즈가 가운데서 들리게 **한 대역씩** 슬라이더(±4dB, 0.5 단위) → '다음'
     - 자세히 = 1k(채널 전체) · 2k · 3k · 4k · 6k · 8k / 자세히 + 10k / 빠르게 = 1k · 4k · 8k. 좌우 차이는 보통 중고역부터라 그 위주
     - 3k: 외이도 공진 구간(2.5~4k)이라 좌우 삽입 깊이·귀 모양 차이가 가장 크게 드러남 → 2k~4k 한 옥타브를 직선으로 잇지 않고 직접 맞춤
     - 10k(선택): IEM 8~12k 좌우 차이용. 다시 낄 때마다 흔들림이 큰 구간이라 기본에선 뺌. 방식을 바꾸면 그 방식에서 안 쓰는 대역 값은 지워짐(이웃 값 사이로 이어짐)
     - 안 맞춘 대역은 이웃 값 사이로 이어짐. 1k 아래는 1k 값 그대로(저역 차이는 씰 확인으로), 10k 위는 서서히 1k 값으로
     - 맞춘 점을 이은 좌우 차이 곡선 → 채널마다 프리앰프 + 피크(1.5k·2k·3k·4k·6k·8k·10k·13k, Q1.4) 최소제곱 피팅 (오차 약 0.2~0.6dB)
     - 큰 쪽을 깎기만 해서 클리핑 없음 (피팅 오버슈트는 양쪽을 같이 낮춰 없앰). 3dB 넘으면 청력 확인 안내
   - **이어 게인 3.5kHz**(PK Q1.4 ≈ 2.5~5kHz, 기준 1kHz): -6 ~ +3 (고정 범위) — 외이도·귓바퀴 공진 대역. 온이어처럼 측정 골을 과보정한 경우를 귀로 되돌리는 게 주 용도라 깎는 쪽을 넓게. 스윕 이동 없음(가장 예민한 대역이라 거짓 표시가 늘어남). 기기 보정 탭의 '이어 게인'(취향, PK 3k Q2)과는 따로 저장 — 타겟을 바꿔도 유지. 둘이 반대 방향이면 기기 보정 탭에 안내
   - **고역 피크 6kHz · 8kHz**(Q2.5) · **10kHz**(Q2): -6 ~ +3 (3.5k 와 같은 하한. 크기 비교 기준 오차 ±2dB 를 감안해 더 넓히지 않음, 스윕으로 위치 이동 가능). 들은 결과가 범위 밖이면 결과표 '합친 값'에 '필요 -7.5 → 범위 끝에 막힘'(주황)
   - **AutoEQ 컷 되돌리기**(해당될 때만): 그 컷과 같은 fc·Q 로 0 ~ 컷 크기(최대 6dB), 올리기만 — 끝까지 올려도 AutoEQ 를 끈 상태까지라 새 피크는 못 만듦. 자리는 저장하지 않고 스윕 위치 + 기기 보정에서 매번 다시 찾음 (AutoEQ 를 다시 해서 컷이 바뀌면 값을 지우고, 같은 자리면 상한만 다시 자름). 해당 없으면 목록에 '해당 없음'으로 건너뜀
   - **초고역은 러프하게**: 2dB 간격, 1dB 단위. 착용마다 흔들림이 큰 대역이라 여러 바퀴(다시 끼우고 평균)는 다른 단계처럼 함
   - **초고역**(HSC 12kHz Q0.71, 기준 8kHz, -4 ~ +4 고정) — 0 = 원래대로
     - 지금 낀 리시버 + 지금 EQ 로 듣고 고르므로, AutoEQ(기본 8kHz 까지)가 못 채운 리시버의 초고역 롤오프도 같이 채움. +4 위는 프리앰프 손해·드라이버 왜곡·청력 편차가 커서 막음. +2 넘게 고르면 '프리앰프가 낮아져요' 안내
   - 앞(기준 1kHz) · 뒤(테스트 대역) 1/3옥타브 노이즈가 번갈아 나옴 → "어느 쪽이 더 큰가"만 고름
   - 두 소리는 '평균적인 귀라면 타겟대로 들릴 때 같은 크기'가 되도록 미리 맞춰 둠: 지금 EQ(이 단계 0)를 거친 고막 응답(보정 결과, 없으면 타겟) - **지금 장비의 DF** = 음장 기준 레벨 → ISO 226 으로 같은 phon (청취 레벨 작게 65 / 보통 75 / 크게 85 dB SPL)
   - 즉 **타겟이 내 귀에 그대로 들리게** 맞추는 것. 테스트 레벨을 3 → 2 → 1 dB 로 움직여 같은 크기 점을 찾고, 그만큼 밴드가 바뀌는 필터 게인으로 바꿈
   - 한계: ISO 226 은 정면 자유음장, DF 는 확산음장이라 ±2dB 정도 오차 가능
   - 장비마다 자기 DF 를 씀 (5128 · 711 · GRAS). 711 과 GRAS DF 는 1~6k 는 1dB 안팎으로 비슷하지만 8~12k 에서 3~5dB(9.4k 에서 최대 9dB, 711 커플러 공진) 달라서 따로 둠. 예전엔 711·GRAS 에 DF 가 없어 이 예측이 등청감 곡선만으로 계산돼 고역 개인화가 틀어졌음
   - 고역 합계 제한: 올리는 쪽은 **고음 셸프 조정분 포함 +3dB**, 깎는 쪽은 피크 합계 -6dB (단계 하한과 같음)
   - 개인화 범위: 단계 고정 범위 + 여러 바퀴 평균(튀는 한 번 제외)·불확실 보수 처리 + 고역 합계 제한 + **이웃 단계(3.5k↔6k↔8k↔10k) 차이 6dB 제한**(엇갈려서 가운데만 좁게 파이는 것 방지)
   - **다른 기기를 따라 하는 타겟이면 개인화를 뺌**: 개인화는 '평균 귀 → 내 귀' 보정이라 평균 귀 기준 타겟(DF · Harman · DF 기반 리뷰어 선호 타겟)에서만 의미가 있음. 다른 이어폰 측정을 타겟으로 쓰면 그 이어폰도 내 귀를 거쳐 들리므로, 얹으면 내 귀 보정이 두 번 들어가 원래 기기와 달라짐
     - 파일만으로는 둘을 구분할 수 없어서 **내 타겟(타겟 업로드·타겟 폴더)을 고를 때 물어봄**. '타겟 업로드'로 다른 기기 측정에서 만든 타겟은 '빼기' 추천, 그 외는 '그대로' 추천. 내장 타겟은 안 물어봄
     - 결정은 타겟마다 앱 설정(`settings.json`)에 저장, '다시 묻지 않기' 가능. 기기 보정 탭 '내 타겟' 아래 체크로 언제든 바꿈
     - 빼면 개인화 필터(이어 게인·고역 피크·컷 되돌리기·초고역) 전부를 저장 EQ·듣기·그래프에서 뺌. 값은 지우지 않음. 좌우 밸런스는 그대로 들어감. 개인화 탭 위에 안내 표시
   - '여기서 확정' · 목록 클릭 이동 · ↶ 되돌리기 · ⟳ 다시 하기 · 건너뛰기
3. **취향** — 저음 → 고음, 단계마다 **후보를 자유롭게 바꿔 들으며 하나 고르기**. 결과는 고른 값 그대로 (내 음악 추천, 체감 음량은 등청감 곡선으로 후보끼리 함께 맞춤)
   - 저음 후보(DF 대비): +2.0 / +4.2 / +5.6 / +8.8 (C3 8.6·C4 9.0 은 0.4dB 차이라 하나로), 고음 후보: -4.8 / -3.4 / -1.8 / 0
   - 후보 버튼(1~4, 숫자 키도 됨)은 적게 → 많이(어둡게 → 밝게) 순서. 값·'평균' 같은 이름은 고른 뒤에만 보여줌(숫자에 끌리지 않게), 처음 틀어 주는 후보는 무작위. 누르면 곡 위치 그대로 바로 바뀜 → '✔ 이걸로 할게요'
   - 단계마다 결정 1번, 전체 2번 (예전: 평균 vs 위·아래 A/B 사다리 + 고를 때마다 순서 바꿔 한 번 더 → 단계당 4~6번, 전체 8~12번이라 너무 많았음. 후보가 4개뿐이라 사다리 이점이 작음). 고음 단계에서 '↶ 이전 단계' = 저음 다시
   - **한쪽만 다시**: 진행 목록의 '저음 양' / '고음 밝기'를 누르면 그 단계만 (다른 쪽은 지금 값 그대로). '취향 맞추기 시작' = 둘 다 처음부터
   - **곡 재생바**: 내 음악으로 비교할 때 재생바를 드래그·클릭해서 원하는 구간(후렴·베이스 라인 등)으로 옮김. 후보는 같은 입력을 보니 바꿔도 같은 위치에서 이어짐. **구간 반복**은 버튼 하나(⟲): 시작할 곳에서 누르고 → 끝낼 곳에서 다시 누르면 그 구간만 반복 → 한 번 더 누르면 해제 (재생바로 구간 밖을 누르면 해제)
   - 비교 소리: 내 음악(추천) 또는 내장 **합성 믹스**(보컬·베이스 라인·드럼·화음, 4마디 루프, 대중음악 평균 스펙트럼에 맞춤). 드럼만 들으면 저음이 가릴 대상이 없어 과하게 고르기 쉬워서 뺌 (재생성: `--only cal_mix assets\signals`)
   - 끝나면 고른 (저음, 고음)을 **그대로** 적용 (MoA 평균 타겟 + 선호도 조정값 → 기기 보정은 그대로)
   - 고른 값이 프리셋과 0.5dB 안이면(예: 합친 저음 8.8 ↔ C3 8.6) 그 프리셋 그대로, 아니면 가까운 프리셋은 **참고로만** 표시 (예: 저음 +4.2·고음 0 → 참고 C2 · MoA 평균)
   - 지금 타겟이 Harman 프리셋(MoA 평균·C1~C4)이면 위처럼 프리셋 값(DF 대비) 그대로 (프리셋은 전부 5128 DF + 틸트 0 이라 기기 보정은 같음)
   - **그 밖의 타겟**(5128 DF + 틸트, 업로드한 타겟 등)이면 **타겟·틸트·점 편집은 그대로** 두고 하만 연구의 '그룹 간 차이'(평균 대비)만 씀: 저음 -3.6 / -1.4 / 0 / +3.2, 고음 -3.0 / -1.6 / 0 / +1.8 dB → 결과는 그 타겟의 저음·고음 조정값 (예전엔 MoA 평균으로 바꿔 버렸음). 가까운 그룹(C1~C4)은 참고로만 표시
4. **내보내기**: 프로필 저장 (기기별) → EqualizerAPO txt / GraphicEQ txt
   - EqualizerAPO txt 맨 위에 개인화 요약 주석 한 줄 (예: `# Personalization: 6k -2.5, 10k -1.0 dB | 3 passes | dropped: 3.5k`, ASCII)
   - 프로필은 상단 바에서도: 불러오기 · 저장(덮어쓰기) · 다른 이름으로 · 삭제 · 새 프로필. 저장 안 한 변경이 있으면 창 제목에 `*`, 새 프로필/불러오기/종료 전에 확인
   - 그래프: 측정치(검은 선) · 타겟 · 보정 결과 · EQ 곡선(옅은 회색 점선) · 취향 범위 띠
   - **EQ 미리 듣기**: 음원 라이브러리(취향 탭과 같은 곡) · 재생 · **곡 재생바**(드래그·클릭으로 위치 이동, 레이어·EQ 끄기를 바꿔도 위치 유지) · EQ 끄기 · 듣기 레이어(기기 보정 / 취향 / 개인화). EqualizerAPO 로 들을 때와 같게 자동 프리앰프만. **EQ 끄기**는 원음을 EQ 켠 소리와 체감 음량이 같게 낮춰서 들려줌 (K-가중 + 음악 평균 스펙트럼, 폰 앱의 꺼짐 비교와 같은 계산 — 예전엔 프리앰프만큼 원음이 커서 음색보다 음량 차이가 먼저 들렸음)
   - **HRTF 크로스피드** (미리 듣기 줄의 체크): 앞 ±30° 스피커 두 개로 듣는 것처럼 좌우를 섞음 — 5128 머리 측정(바닥 반사 없는 HRIR)에서 뽑은 IIR. 일반 크로스피드(반대쪽에 지연 + 저역 통과)와 달리 양쪽 경로 모두 HRTF 크기·시간차
     - 경로 4개 = 같은 쪽 귀(바이쿼드 8개) · 반대쪽 귀(지연 296μs + 바이쿼드 7개) · 두 채널에 먼저 거는 가운데 보정(바이쿼드 6개). HRTF 는 '최소위상 + 지연'으로 바꿔도 구분이 안 된다는 연구가 있어서 크기만 맞춤 (오차 0.3dB)
     - 측정 HRIR 의 전 방향 평균(확산음장)으로 나눔 → 헤드폰 EQ 타겟(DF 기준)과 귀 응답이 두 번 겹치지 않고 방향에 따른 차이만 남음. 1/3 옥타브로 부드럽게(남의 귓바퀴 노치는 앞뒤 혼동만 늘림), 200Hz 아래는 크기 차이 없이 시간차만. **극저역 살리기**: 그대로면 저역에서 좌우가 반씩 섞여 좌우가 다른 저음은 -3dB, 반대 위상 저음은 -27dB 로 사라져서 반대쪽 귀 경로에 80Hz 로우셸프 -20dB 를 걸고 가운데 보정으로 모노 저음 크기를 되돌림 (160Hz 위는 예전과 같음)
     - 가운데 소리(L=R)는 켜기 전과 같은 음색·크기 (±1dB, 1kHz 위는 두 귀 파워 합 기준 — 콤필터 골까지 메우면 한쪽 소리가 거칠어짐)
     - 처리 순서: 크로스피드 → 헤드폰 EQ → 좌우 밸런스. 더해질 수 있는 만큼(+3.4dB, 리버브까지 +3.8dB) 프리앰프를 더 내림 (txt·WAV·미리 듣기·화면 표시 모두)
     - EqualizerAPO txt: `Copy`(가상 채널 XL·XR) + `Delay` + 채널별 필터로 그대로 들어감 (EqualizerAPO 1.2 이상). GraphicEQ 엔 안 들어감
     - 컨볼루션 WAV: EqualizerAPO 의 `Convolution` 은 IR 채널을 출력에 하나씩만 걸어서(1번 → L, 2번 → R) 4채널 true stereo 를 그대로 못 씀 (L 에 같은 쪽 경로, R 에 반대쪽 경로가 걸려 임밸) → 레이트마다 입력 L 용 · R 용 스테레오 WAV(`이름_fromL.wav` · `_fromR.wav`) + 가상 채널로 둘을 걸고 더하는 `이름 EqualizerAPO.txt` 를 같이 저장 (txt 를 Include, WAV 는 같은 폴더)
     - WAV 저장: 크로스피드를 끄면 저장 창에서 파일 이름을 정함(레이트가 여러 개면 이름_레이트), 켜면 파일이 3개씩이라 폴더만 고름 (이름 = 프로필 이름의 영문·숫자 — EqualizerAPO 가 txt 안 한글 파일 이름을 깨뜨릴 수 있어서). 레이트는 44.1k · 48k · 96k
     - 리버브를 켠 채 EqualizerAPO txt 저장·복사를 누르면 '리버브는 txt 에 안 들어가요'를 한 번 물어봄
     - 저장·복사하면 창 위에 '저장했어요'가 잠깐 뜸 (확인 버튼 없이 사라짐)
     - **리버브 추가**: 작은 방 느낌의 합성 울림 — 첫 반사 9ms 뒤(가까우면 직접음과 겹쳐 콤필터로 탁해짐) 3개 + 대역별로 줄어드는 무상관 꼬리(잔향 0.21~0.30초, 150Hz 아래 없음). 리버브가 더하는 파워만큼 전체를 주파수별로 내려서 켜도 음색이 그대로(±1dB). **양 슬라이더**(0~100%, 기본 50%) — 켜면 옆에 나옴. 100% = 직접음 대비 -9dB, 50% = -15dB, 0% = -21dB (프로필에 저장, 멈추면 한 번 다시 만듦). 바이쿼드로는 못 만들어서 컨볼루션 WAV·폰(컨볼루션 모드)·미리 듣기에만 (txt 엔 없음)
     - **머리 크기 맞춤** (체크 옆 '머리'·'좌우'): 너비 = 반대쪽 귀까지 지연(한 칸 = 48kHz 한 샘플 ≈ 21μs, -2~+2), 좌우 = 반대쪽 귀 경로 크기(한 칸 1.5dB, 또렷 = 덜 섞임). 24개 조합을 미리 만들어 둠 — 가운데 보정은 기본 것 뒤에 보정 필터(PK 최대 4개)를 덧붙여 바꿔도 가운데 소리 음색·크기가 그대로(±1dB, 기본과 같은 기준). 지연은 정수 샘플이라 EqualizerAPO `Delay` 와 미리 듣기가 같은 소리. 프로필에 저장(`spatial.width` · `shadow`). 폰은 같은 24개를 내장하고 듣고 고르기로 맞춤
     - 프로필에 저장. 모델 다시 만들기: `python tools\make_spatial.py <HRIR .sofa>` 다음 `python tools\make_spatial_heads.py` (h5py 필요, 앱은 결과 JSON 만 씀)
   - **📱 폰으로 주고받기**: 같은 와이파이의 폰 앱([DDALKKAK-EQ-Mobile](https://github.com/tetomikubobim/DDALKKAK-EQ-Mobile), 안드로이드, 개발 중)으로 지금 보정값을 보냄 — PEQ·프리앰프·좌우 밸런스·그래프 곡선·컨볼루션 IR(44.1k·48k)
     - 처음 한 번 QR 로 페어링 → 다음부터는 이 창을 열어 두고 폰에서 '다시 받기' (UDP 로 PC 를 찾아서 IP 가 바뀌어도 됨)
     - 창이 열려 있을 때만 서버가 켜짐 (토큰 필요). 처음엔 Windows 방화벽 허용 창이 뜸. '페어링 초기화'로 새 QR
     - 크로스피드·리버브는 보내지 않음: 측정과 무관한 고정 필터라 폰 앱에 같은 모델이 들어 있고, 폰에서 프로필과 따로 켜고 리버브 양을 조절 (컨볼루션 모드)
     - **폰 → PC**: 폰 앱 프로필 화면 → 'PC로'로 폰에서 고친·만든 프리셋을 받아 PC 프로필로 저장 (프로필 목록에 바로 보임). 폰에서 개인화·취향까지 했으면 그 과정까지 옮겨져서 PC 에서 이어서 고칠 수 있음. 같은 이름이면 폰에서 덮어쓰기 / 새 이름을 고름
     - **폰 권한 설정 (USB)**: 폰 앱이 유튜브처럼 재생을 알려 주지 않는 앱까지 찾게 DUMP 권한을 줌 (한 번이면 앱을 지우기 전까지 유지). 폰 개발자 옵션 → USB 디버깅 켜고 연결 → 버튼. adb 가 없으면 Google 공식 platform-tools 를 `%APPDATA%\DDALKKAK_EQ\platform-tools` 에 받음 (물어보고)
     - 형식·계산 약속: `docs\mobile\protocol.md` · 폰 앱 단위 테스트용 기준값: `docs\mobile\golden.json` (재생성: `python tools\make_mobile_golden.py`)

## 보정 구조

```
최종 EQ = 기기 보정 (측정치 → 기준 타겟 + 틸트 + [MoA 계열이면 MoA 평균 셸프] + 그래프 점 편집, PEQ 자동 피팅, 20~8000Hz)
        + 취향 필터 = MoA 평균에서 달라진 만큼만 (저음 LSC 164Hz Q0.4 / 고음 HSC 4304Hz Q0.41 — C1~C4·취향 탭·선호도 조정)
          → MoA 평균 그대로면 취향 필터 없음. C1~C4 로 바꿔도 선보정 기준이 같아서 AutoEQ 다시 안 함
          → 예전(v4 이하) 프로필은 기기 보정이 DF 기준이라, 불러올 때 MoA 셸프를 기기 보정 쪽에 붙여 소리를 그대로 유지
        + 초고역 개인화 (HSC 12kHz Q0.71)
        + 개인화 피크 (PK 6kHz · 8kHz Q2.5 / 10kHz Q2)
```

### 타겟
| 타겟 | 정의 | 틸트 |
|---|---|---|
| Harman 2025 MoA Average | 5128 DF + 저음 +5.6 / 고음 -1.8 (원본 파일과 오차 RMS 0.04dB) | 잠금 (0) |
| C1 저음 조금 적게·고음 조금 어둡게 (36%) | 5128 DF + 저음 +4.2 / 고음 -3.4 (평균 대비 -1.4 / -1.6) | 잠금 |
| C2 저음 적게·고음 밝게 (31%) | 5128 DF + 저음 +2.0 / 고음 0 (평균 대비 -3.6 / +1.8) | 잠금 |
| C3 저음 많이·고음 밝게 (16.5%) | 5128 DF + 저음 +8.6 / 고음 0 (평균 대비 +3.0 / +1.8) | 잠금 |
| C4 저음 많이·고음 어둡게 (16.5%) | 5128 DF + 저음 +9.0 / 고음 -4.8 (평균 대비 +3.4 / -3.0) | 잠금 |
| 5128 DF | DF 그대로 | 기본 -1.0 (= Squig WARM DF), 조절 가능 |
| 711 · GRAS: Harman IE 2019v2 / OE 2018 / OE 2018 linear | 파일 그대로 (MoA 프리셋·취향 범위 띠는 5128 전용) | 기본 0, 조절 가능 |
| 711 DF · GRAS DF | DF 그대로 (이어폰·헤드폰 같은 파일) | 기본 -1.0, 조절 가능 |

- **기본 타겟**: 5128 이어폰 = Harman 2025 MoA Average, 5128 헤드폰 = 5128 DF + 틸트 -1 (Warm DF). 711·GRAS 는 이어폰 = Harman IE 2019v2, 헤드폰 = Harman OE 2018 (DF 는 고를 수만 있음). Harman 2025 연구는 이어폰만 대상이라 헤드폰엔 근거가 없음 — 헤드폰도 MoA·C1~C4 를 고를 수는 있고, 취향 탭에 '이어폰 연구라 참고용' 안내
- C1~C4 이름은 **평균 대비** (값은 DF 대비라 예전 이름 '고음 그대로'는 'DF 그대로' = 평균보다 1.8dB 밝다는 뜻이었음). 예전 이름으로 저장된 프로필도 그대로 불러옴

- 틸트는 Squig 방식: `틸트 × log2(f / 1kHz)` 를 타겟에 더함. **DF 타겟만 기본 -1.0**, Harman 같은 완성형 타겟·사용자 타겟은 기본 0 (파일 모양 그대로 — 예전엔 -1 이 붙어 IE 2019v2 의 20Hz 가 +7.6 → +13.3 으로 보였음). 저음·고음 셸프를 올리면서 틸트까지 주면 기울기가 두 번 들어가니 둘 중 하나만
- 타겟 높이 맞춤: 파일마다 기준이 달라서(상대값 0 근처 / REW 로 뽑은 절대 음압 87dB 등) DF 가 아닌 타겟은 300Hz~3kHz 평균을 5128 DF 와 같은 5.6dB 로 맞춰 읽음. 모양은 그대로라 EQ 결과는 같고, 그래프 범위 밖에 그려지지 않음
- 앱을 켜 둔 채 타겟 파일을 바꿔 넣어도 창으로 돌아오면 다시 읽음 (지금 타겟 곡선이 바뀌면 AutoEQ 다시, 틸트·취향 조정은 유지)
- 받은 타겟 중 이어폰용/헤드폰용 5128 DF·MoA 는 같은 파일이었고, WARM DF 도 DF 와 같은 파일이었음 (Squig 틸트는 다운로드 파일에 안 들어감)
- 취향 범위(DF 대비): MoA 저음 +2~+9 · DF 저음 0~+9 · 고음 -5~+2 · 3kHz ±2
- 근거: Sean Olive, *Determining the Preferred In-ear Headphone Target Response using a Method of Adjustment*, AES Int. Conf. on Headphone Technology 2025

### AutoEQ (PEQ — 그래픽 EQ 아님)
- 설정 기본값: 주파수 범위 20~8000Hz · 게인 범위 -12~+12dB · Q 범위 0.5~3.0 · 필터 10개 (Squig 기준에서 범위 상한 8k, Q 상한 3.0 으로 바꿈)
- 범위 밖은 '건드리지 않음(0dB 유지)' — 셸프 꼬리가 초고역을 깎지 않게. 6~8k 측정 피크는 남으면 치찰이 튀어서 8k 까지 보정, 그 위는 개인화
- 중고역 부스트 상한 (깎기는 제한 없음): 1kHz 아래 게인 범위(+12) → 1~2kHz 점점 줄어 → **2kHz 위 +6dB**. 그 안에서 넓은 추세(2옥타브 중앙값)보다 더 메우는 **좁은 골은 +3dB** 까지 — 좁은 골은 측정 위치·삽입 깊이 탓이 많아 메우면 쏘기 쉬움, 넓게 모자란 부분(리시버 롤오프)은 +6 까지 채움
- **좁은 골 제한은 60Hz 위 전 대역**: 저역의 좁고 깊은 딥(헤드폰 패드·하우징 공진, 측정 더미와 패드가 닿는 모양)도 추세 +3 까지만 메움. 사람·착용마다 위치가 바뀌고, 상쇄로 생긴 딥은 부스트해도 잘 안 올라와 헤드룸만 먹음. 넓게 빠진 저음은 그대로 채움(합계 +12·극저역 +6 안에서). 패드 딥에는 다시 얹어 잰 측정 여러 개를 같이 넣어 평균하는 게 가장 좋음
- 필터 구성: 로우 셸프 1 + 하이 셸프 1 + 나머지 피크. 셸프 Q 는 1.0 이하 (크면 셸프 끝에 혹이 생김)
- 대역별 Q 제한: 5kHz 아래 설정값 → 5~8kHz 점점 줄어듦 → 8kHz 위 2 이하
- 스무딩: 1.5kHz 아래 1/6옥타브 → 2.5~6kHz 1/4 (좁은 골을 덜 따라가게) → 10kHz 위 1/3 · 8k 위 가중치 낮춤 · 16k 위 무시
- 서로 상쇄하는 큰 필터 쌍을 막는 게인 규제. 그 규제 때문에 '같은 필터 두 개'(하나를 반씩 나눔)가 생기기 쉬워서, 생기면 바로 하나로 합치고 빈 자리는 다른 곳에 씀. Q·부스트 상한에 막혀 안 줄어드는 자리에는 피크를 다시 넣지 않음
- **게인 범위 상한 = 합계 한도**: 기기 보정 + 취향 + 개인화를 합친 부스트가 어느 주파수에서도 상한(기본 +12dB)을 넘지 않게 기기 보정 몫을 줄임. AutoEQ 뒤에 취향·개인화를 바꿔 넘으면 기기 보정·내보내기 탭에 경고 → AutoEQ 다시
- **극저역**: 40Hz 아래는 측정치 롤오프를 채우는 부스트를 +6dB 까지만 (80Hz 에서 보통 상한으로). 작은 드라이버·오픈형은 그 대역을 물리적으로 못 내서 더 올리면 왜곡과 음량 손해만 커짐
  - 타겟에 미리 넣은 셸프(MoA 계열의 저음 +5.6 등)도 극저역에선 한도를 늘리지 않음 (40Hz 아래 0 → 80Hz 에서 전부 허용). 예전엔 MoA 타겟이면 극저역 한도가 +6 + 5.6 이라 KSC75 같은 롤오프 기기의 20Hz 를 +11dB 넘게 올렸음 → 이제 +6 안
  - 취향에서 저음을 더 올리면(기기 보정 밖에 얹는 저음 셸프) 그만큼 극저역 채우기 한도에서 뺌 (40Hz 아래 전부 → 80Hz 에서 0) → 극저역 합계는 취향 전과 같고 80Hz 위만 취향만큼 올라감. 취향 저음이 바뀌면 AutoEQ 를 자동으로 다시 함 (예전엔 셸프가 롤오프 구간까지 그대로 더 올려서 무리하게 메웠고, 필터 재계산도 셸프를 빼고 계산해서 그대로였음). 불러온 프로필은 저장된 필터 그대로 — '필터 재계산'을 누르면 새 한도로
- **프리앰프**: 10Hz~22kHz 로 계산 (저음 셸프는 20Hz 아래에서도 계속 올라감 — 20Hz 부터만 보면 EqualizerAPO 가 클리핑 경고), 파일에 적히는 반올림 값 기준 · 0.1dB 단위로 내림

### 개인화 (A/B)
- 각 단계 필터 게인을 이분 탐색 (간격 4 → 2 → 1 → 0.5 dB, 약 4회 선택)
- A/B 순서 무작위, **K-weighting(BS.1770) 음량 자동 맞춤**, 30ms 크로스페이드로 전환음 없음

## 취향 범위 띠
- Harman 2025 연구(이어폰, 36명)에서 청취자들이 고른 범위 = **5128 DF + 저음 +2~+9 / 고음 -5~+2 dB** (같은 셸프 필터: LSC 164Hz Q0.4 · HSC 4304Hz Q0.41, 논문 그대로 20kHz 까지 — 공개된 MoA 파일과 18kHz 까지 0.2dB 안으로 같음). 기기 보정·내보내기 그래프에 회색 띠로, DF 기준 고정. **5128 에서만 표시** — 연구 값이 5128 DF 기준이라 711·GRAS DF 에 얹으면 근거가 없음
- 참고용 표시만 — 판정·제한은 안 함 (이 프로그램은 측정 평가 도구가 아니라서). 헤드폰도 같은 띠를 보여 주지만 연구 근거는 이어폰뿐
- 취향 단계의 조절 범위도 같은 연구 범위 (타겟 기준 상대값으로)
- 예전엔 Headphones.com Preference Bounds(공개 그림을 디지타이즈)를 썼는데 뺌 — 결과에 주는 영향이 작고, 남의 그림을 옮긴 데이터라 배포가 애매해서

## 좌우 측정 고르기
- FR 업로드에서 L/R 을 같이 고르면 **바로 그래프 창**이 떠서 좌우 측정·평균·타겟을 겹쳐 보고 **평균 / L 만 / R 만** 중 고름 (좌우 측정이 틀어진 경우가 많아서)
- 나중에 바꾸려면 EQ 화면 '보정에 쓸 측정'. 파일 이름에 L/R(Left/Right)이 있으면 L·R 로 표시
- 좌우 모양 차이(100Hz~8kHz RMS)가 1.5dB 넘으면 경고, 안 고른 쪽은 그래프에 옅은 회색
- 좌우 차이는 측정이 아니라 개인화 탭 '좌우 밸런스'로 맞춤 → EqualizerAPO 에 `Channel: L` / `Channel: R` 블록으로 내보냄 (GraphicEQ 는 좌우를 못 담아서 빠짐)

## 듣기 레이어
- 내보내기 '듣기: 기기 보정 / 취향 / 개인화 / 좌우' 체크로 각 단계를 껐다 켜며 비교 (듣기에만 적용, 저장 EQ 는 그대로)
- 그래프의 보라색 점선 = 내 타겟 + 개인화 (보정 결과가 따라가는 곡선)

## 볼륨 · 자동 프리앰프 · 클리핑
- 볼륨 기본 -6dB (최대 0dB). 출력이 낮은 앰프는 볼륨을 0 가까이 두고 윈도우/앰프 쪽에서 올리기
- 자동 프리앰프: 재생 중인 EQ 의 최대 부스트 + 0.5dB 만큼 내부에서 낮춤 (EqualizerAPO Preamp 와 같은 개념, 볼륨 슬라이더는 안 건드림)
- 저음·고음 A/B: 등청감 곡선으로 체감 음량 맞춤 + 자동 프리앰프 한도 · 피크 A/B: 같은 게인 · EQ 미리 듣기: 자동 프리앰프만
- 출력이 0dBFS 를 넘으면 상단 표시등이 2초간 빨간불, 정지할 때까지 횟수 기록

## 파일 위치
- 프로필: `%APPDATA%\DDALKKAK_EQ\profiles\*.json`
- 음원 라이브러리: `%APPDATA%\DDALKKAK_EQ\music_library.json` (한 번 불러온 곡 경로 최대 50개 + 마지막 곡. 파일 자체는 복사 안 함 — 옮기면 목록에서 빼라고 물어봄)
- 사용자 타겟: `%APPDATA%\DDALKKAK_EQ\targets\<장비>\<IEM|HP>\*.txt` (앱의 '타겟 폴더 열기')
  - 파일 이름에 DF 가 들어가면 DF 타겟(기본 틸트 -1), 이름이 'WARM' 이 들어간 파일은 무시 (틸트로 대체)
- 앱 아이콘: 원본 `icon.png`(정사각·투명 배경) → `python tools\make_icons.py --android <안드로이드 저장소>` 로 `assets\ui\icon.png`·`icon.ico`(exe)와 안드로이드 적응형 아이콘(배경 짙은 파란색)을 같이 만듦
- 배포용 가이드 이미지: `docs\guide\01~07_*.png` (재생성: `python tools\make_guide.py` — 실제 화면을 화면 밖에서 띄워 캡처하고 번호·설명을 그림. 예시 측정치는 가상 데이터, 소리·네트워크 없음. 화면이 바뀌면 다시 돌리면 됨)
- 내장 신호: `assets\signals\mix.wav` 하나 (취향 탭 비교용 합성 믹스, 재생성: `python tools\generate_signals.py --only cal_mix assets\signals`). 개인화·씰 확인·스윕은 파일 없이 노이즈·사인파를 즉석에서 만듦 (예전 A/B 용 chime·drum·hihat_open·rumble·sparkle 은 안 써서 지움)
- 재생 음원 음량: 내장 믹스·업로드 곡 모두 불러올 때 **-14 LUFS**(스포티파이 기본 정규화와 같음, BS.1770 게이트 적용)로 맞춤. 피크가 -1dBFS 를 넘으면 거기까지만 올림(조용한 곡). EQ 부스트는 재생할 때 자동 프리앰프가 따로 낮춤 → 볼륨 기본값 0dB
- EqualizerAPO 파일 주석은 영문만 (버전에 따른 인코딩 문제 방지)

## 테스트
```
python tests\test_core.py      # 파싱·타겟 재현·피팅·계단법·내보내기·프로필
python tests\test_audio.py     # 크로스페이드 끊김·음량 맞춤·신호 로딩
python tests\test_state.py     # 전체 상태 흐름
python tests\test_ui_flow.py   # 가짜 Qt로 화면 흐름 (PySide6 없이)
python tests\test_spatial.py   # HRTF 크로스피드: 대칭·지연·가운데 소리·리버브·txt/WAV (폰 묶음엔 없음)
python tests\test_mobile.py    # 폰으로 주고받기: 묶음 형식·서버 토큰·UDP 찾기 (로컬 루프백만)
python tests\test_update.py    # 업데이트: 버전 비교·릴리스 고르기·zip 검사·폴더 교체/되돌리기 (네트워크 없이)
```

## 알아 둘 점
- 취향 연구는 **이어폰** 대상. 헤드폰에 같은 범위를 쓰는 건 근거가 더 필요함
- MP3는 16k 위가 잘려 있어 초고역 판단엔 내장 신호를 쓸 것
- 측정치 장비와 타겟 장비가 다르면 결과가 틀어짐

## 라이선스
- 이 프로그램의 코드: [MIT](LICENSE)
- 함께 묶는 오픈소스(Qt/PySide6 LGPL 등)와 데이터 출처: `release\라이선스_고지.txt`, `release\읽어주세요.txt`, `release\licenses\`
- Harman·Squiglink·EqualizerAPO·AutoEQ 와 관련 없는 개인 프로젝트

</details>
- 알림창은 시스템 소리 없이 뜸 (Windows 에서 Qt 가 아이콘 종류에 맞춰 내는 소리 — 프리앰프 때문에 볼륨을 크게 올려 두면 아주 크게 들렸음). 아이콘 그림은 그대로
