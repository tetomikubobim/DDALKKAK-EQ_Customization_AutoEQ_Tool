<div align="center">

<img src="assets/ui/splash.png" width="200" alt="">

# 딸깍EQ

**헤드폰 · 이어폰을 고르면, 컴퓨터 소리 전체가 내 귀에 맞게 바뀌어요.**

[![다운로드](https://img.shields.io/github/v/release/tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool?label=%EB%8B%A4%EC%9A%B4%EB%A1%9C%EB%93%9C&style=for-the-badge&color=DD4B5C)](https://github.com/tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool/releases/latest)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-ffdd00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/tetomikubobim)

Windows 10 · 11 (64비트) · 무료 · 다른 EQ 프로그램 필요 없음

[짧은 가이드](docs/GUIDE.md) · [상세 설명](docs/DETAILS.md) · [안드로이드 앱](https://github.com/tetomikubobim/DDALKKAK-EQ-Mobile) · [English](#english)

<img src="docs/images/main.png" alt="딸깍EQ 메인 화면">

</div>

## 시작하기

1. **설치** — [최신 버전](https://github.com/tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool/releases/latest)의 `DDALKKAK_EQ_setup_v….exe` 실행
2. **장치 연결** — 듣는 헤드폰 · 스피커 고르기
3. **헤드폰 · 이어폰 찾기** — 이름으로 찾으면 자동 보정 끝

> 1.x 를 쓰고 있었다면 설치한 뒤 예전 폴더만 지우세요. 프로필과 설정은 그대로예요.
> Windows 경고가 뜨면 '추가 정보' → '실행'을 누르세요 (서명 안 된 개인 제작 프로그램이라 떠요).

## 뭐가 다른가요

| | |
|---|---|
| **과하지 않은 Auto EQ** | 뾰족한 골이나 초고역을 억지로 채우지 않아요. 좌우 차이도 맞출 수 있어요 |
| **★ 내 귀에 맞추는 개인화** | 측정 장비와 내 귀는 고음이 다르게 들려요. 두 소리의 크기를 비교하면 그 차이만큼 필터를 고쳐요 |
| **마음대로 바꾸는 타겟** | Harman 2025 연구의 취향별 타겟을 고르거나, 그래프를 끌어서 직접 그려요. 다른 이어폰 소리를 흉내 낼 수도 있어요 |
| **자체 엔진** | 컴퓨터 소리 전체에 바로 걸려요. ASIO 와 VST 도 되고, Equalizer APO 와 같이 깔려 있어도 돼요 |

## 기능

- **보정** — Auto EQ · PEQ · 그래픽 EQ · 컨볼루션 · VST2/3, 장치마다 따로
- **모드** — 스피커 / 헤드폰처럼 켜고 끈 상태와 DSP 값을 저장해 두고 단축키로 한 번에 전환, 장치마다 따로, 게임 · 앱에 따라 자동으로도
- **AI EQ** — "보컬을 앞으로"처럼 말하면 필터를 제안 (내 API 키 · Ollama, 또는 쓰던 AI 채팅에 복사)
- **DSP** — 쓸 것만 골라 넣는 소리 꾸미기: 또렷하고 풍성하게 하는 딸깍 인핸서, 따뜻하고 도톰한 딸깍 진공관, 맨 밑의 저음을 키우는 딥 베이스, 작은 스피커용 가상 저음, 스피커로 듣는 듯한 크로스피드, 리버브, 작은 소리용 라우드니스 보정, 치찰음만 줄이는 디에서, 곡마다 다른 크기를 맞추는 자동 노멀라이즈
- **스템EQ** — 나오는 소리를 보컬 · 베이스 · 드럼 등으로 실시간 분리해서 따로 조절, 곡마다 기억 (외장 그래픽 카드 필요 · 엔비디아 · AMD · 인텔, 소리가 0.6초 이상 늦어짐)
- **가사** — 스포티파이 · 유튜브 등에서 나오는 곡의 싱크 가사, AI 번역, 화면 가득 움직이는 글자 (테마 19가지), 늘 위에 뜨는 작은 창, 싱크 자동 보정
- **노래방** — 나오는 노래의 보컬만 빼고 반주에 맞춰 부르기. 부르는 글자에 색이 차오르고, 마이크를 고르면 점수도 나와요 (외장 그래픽 카드 필요)
- **그 밖에** — 폰으로 보정값 보내기, 월페이퍼, 자동 백업, 문제를 찾아 주는 점검하기

<div align="center"><img src="docs/images/lyrics.png" alt="가사 테마"></div>

## 개인정보

소리는 PC 밖으로 나가지 않아요. 인터넷을 쓰는 것은 아래뿐이에요.

- 측정 검색: Squiglink · AutoEq 저장소에서 받아 오기
- 가사 탭을 연 동안: 곡 제목과 가수를 알송(암호화 안 된 http) · LRCLIB 에 보냄
- AI: 직접 연결했을 때만, 부탁에 필요한 글(가사 · 곡 정보 · EQ 숫자 등)만
- 업데이트 확인(GitHub), 스템 분리 · 노래방 모델 받기(처음 한 번), 직접 누른 '로그 보내기'

## 라이선스

**[GPLv3](LICENSE)** — 자유롭게 쓰고 고치고 나눌 수 있어요. 대신 이 코드를 넣은 프로그램을 배포하려면 **그 프로그램도 GPLv3 로 소스를 공개**해야 해요.

- 예외와 이름 사용: [NOTICE](NOTICE.md) · 함께 쓰는 오픈소스: [라이선스 고지](release/라이선스_고지.txt)
- 1.x 로 공개한 코드는 그때의 MIT 라이선스 그대로예요
- Harman · Squiglink · Equalizer APO 등과 관련 없는 개인 프로젝트예요

Special thanks to Dr. Sean Olive and Squiglink

### 참고한 프로젝트

자체 엔진을 만들 때 설계를 참고했어요. 코드는 가져오지 않고 새로 짰어요.

- [Equalizer APO](https://sourceforge.net/projects/equalizerapo/) — Windows 시스템 전체 EQ 의 원조
- [EqualizerAPO-XT](https://github.com/115dkk/EqualizerAPO-XT) — VST 보호 · ASIO 등을 더한 Equalizer APO 확장판

---

## English

**Pick your headphones, and every sound on your PC is tuned to your ears.** Free, for Windows 10/11 (64-bit). No other EQ software needed. The UI is in Korean.

1. **Install** — run `DDALKKAK_EQ_setup_v….exe` from the [latest release](https://github.com/tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool/releases/latest). If SmartScreen warns, choose "More info" → "Run anyway" (the app is not code-signed).
2. **Connect a device** — choose the headphones or speakers you listen on (장치 연결…).
3. **Find your headphones** — search by name (헤드폰 · 이어폰 찾기…) and the correction is applied.

Coming from 1.x? Install, then delete the old folder. Your profiles are kept.

**What makes it different**

- **Careful Auto EQ** that does not over-correct narrow dips or the top octave, with optional left/right matching
- **★ Personalization**: your ear and the measurement rig hear treble differently. Compare the loudness of two noises and the filters are adjusted by that difference
- **Targets you can shape**: presets from the Harman 2025 listener study, drag-to-edit curves, or another IEM as the target
- **Its own system-wide engine** (APO), with ASIO and VST2/3 support. It can coexist with Equalizer APO

Also included: AI EQ, DSP effects (clarity, crossfeed, reverb, loudness), real-time stem EQ (dedicated GPU required), synced lyrics with kinetic typography, and an [Android companion app](https://github.com/tetomikubobim/DDALKKAK-EQ-Mobile).

**License:** [GPLv3](LICENSE), with exceptions in [NOTICE](NOTICE.md). Any program you distribute that includes this code must also be released under GPLv3 with its source. Code published as 1.x remains under MIT.

**Reference projects:** the engine's design was informed by [Equalizer APO](https://sourceforge.net/projects/equalizerapo/) and [EqualizerAPO-XT](https://github.com/115dkk/EqualizerAPO-XT). No code was copied; the engine is written from scratch.
