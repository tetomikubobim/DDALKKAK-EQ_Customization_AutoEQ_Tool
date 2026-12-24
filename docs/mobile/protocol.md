# DDALKKAK EQ 폰 앱 — 연동 프로토콜 · 설계 메모

PC 프로그램(만드는 곳) → 안드로이드 앱(적용하는 곳). 이 문서는 앱을 만들 때 따를 약속이에요.
PC 쪽 구현: `app/core/mobile.py`(묶음) · `app/core/phone_link.py`(서버) · `app/ui/phone_dialog.py`(창).

## 1. 앱 설계 (정한 것)

| 항목 | 결정 |
|---|---|
| PEQ 전역 적용 | `DynamicsProcessing`(API 28+). 플레이어가 알리는 세션(`ACTION_OPEN_AUDIO_EFFECT_CONTROL_SESSION`)마다 붙이고, 안 알리는 앱용으로 세션 0도. PEQ 응답을 촘촘한 대역(≈100개, 로그 간격)에 찍어 넣음. 채널별 설정으로 좌우 밸런스 |
| 컨볼루션 | `AudioPlaybackCapture`(API 29+) → NDK 분할 FFT 컨볼루션 → 다시 재생. '음악 전용 고급 모드' (지연 수십~100ms, 캡처 막은 앱은 안 됨, 시작마다 동의) |
| 루트 | 안 씀 |
| 스택 | Kotlin + Jetpack Compose, 컨볼루션 엔진만 C++(NDK) |
| 필터 편집 | 그래프는 보기 전용. 필터는 주파수·게인·Q 숫자 입력 (메인 수정은 PC) |
| 그래프 | 측정치 · 타겟 · EQ 곡선 · 예상 보정 결과(측정치 + EQ) |
| 프리앰프 | 자동 계산 + 클리핑 경고 (§4.2) |
| 꺼짐 비교 | 음량 맞춤 (§4.3) |
| 출력 기기별 자동 전환 | `AudioDeviceCallback` 으로 블루투스 이름·USB DAC 를 보고 프로필 전환 |
| IR 샘플레이트 | 출력 레이트와 같은 IR 사용. 폰이 필터로 직접 만듦 (`Convolver.irFor`). PC 가 보내는 44.1k·48k IR 은 폰 v1.3.0 까지만 받아 감 |
| 좌우 밸런스 | 폰에서도 맞춤. 필터를 덧붙이지 않고 **같은 대역 값을 고쳐 쓰고 다시 피팅** (§4.4). 화면에 'PC 값 / 폰에서 고침' 표시 |
| 노멀라이즈 | 안 함 (곡 간 실시간 맞춤은 셈여림을 망치기 쉽고, 프로필 간 맞춤은 프리앰프를 크게 낮춘 프리셋이 있으면 오히려 해로움) |
| PC 연동 | QR 페어링 + 같은 와이파이 (§2) |

## 2. 연동

### 2.1 QR (처음 한 번)
PC '폰으로 보정값 보내기' 창의 QR:
```
ddeq://pair?v=1&id=<pc_id>&t=<token>&p=<port>&h=<ip1>,<ip2>&n=<pc_name>
```
- `id`: PC 식별자(hex 12자), `t`: 비밀 토큰(URL 인코딩), `p`: HTTP 포트(보통 47811), `h`: PC 의 사설망 IPv4 (기본 경로 쪽이 앞), `n`: PC 이름
- 앱은 `h` 의 주소를 차례로 `/v1/info` 로 시도해서 되는 주소를 씀
- 앱은 `{id, token, name, 마지막 ip, 마지막 port}` 를 저장 (= 페어링)

### 2.2 다시 받기 (QR 없이)
PC 에서 '폰으로 보정값 보내기' 창이 열려 있으면:
1. 마지막 ip:port 로 `/v1/info` 시도
2. 실패하면 UDP 브로드캐스트 `255.255.255.255:47810` 로 `DDEQ_DISCOVER <pc_id>` (ASCII)
3. 그 PC 가 `DDEQ_HERE <pc_id> <port>` 로 답함 → 보낸 주소가 PC IP
4. 안 되면 'QR 다시 찍기' 안내

PC 에서 '페어링 초기화'를 하면 id·토큰이 바뀌어서 예전 페어링은 401/무응답 → 앱은 QR 을 다시 찍으라고 안내.

### 2.3 HTTP
모든 요청에 `Authorization: Bearer <token>` (GET 은 `?t=<token>` 도 됨). 틀리면 401.

| 경로 | 내용 |
|---|---|
| `GET /v1/info` | `{format:"ddalkkak-link", version:1, pc_id, pc_name, profile:{name,kind,target}, created, scope}` — `scope`(PC v2.0+, 가산적): PC 전역 적용에 켜진 것 `[{kind, name, where, why}]`, `kind` = profile·crossfeed·preset·vst·speaker, `where` = `phone`(묶음으로 감) · `builtin`(폰 앱 내장, 따로 켬) · `convertible`(PK·셸프만 있는 APO 프리셋 — PC 에서 프로필로 옮기면 폰에도) · `pc`(PC 에서만: VST·Copy·컨볼루션·스피커 모드 등). 앱은 모르면 무시 |
| `GET /v1/bundle` | 묶음 JSON (§3) |
| `GET /v1/ir/<rate>.wav` | IR (32bit float 스테레오 WAV). 경로는 묶음의 `convolution[].path`. 폰 v1.3.0 까지만 씀 (그 뒤로는 안 받음) — 예전 앱 때문에 계속 보냄 |
| `POST /v1/upload[?overwrite=1]` | 폰 → PC 프리셋 (아래). 200 `{ok, name, overwritten}` · 같은 이름이 있으면 409 (폰이 덮어쓰기/새 이름을 물어봄) · 형식 오류 400 · 256KB 넘으면 413 |

폰 프리셋 JSON: `{format:"ddalkkak-phone-preset", version:1, name, source:{pc_id, pc_profile}|null, preamp,
filters:[{type,fc,gain,q,enabled}], channels:{L:{preamp,filters}, R:{...}}|null, balance:{1k:..}|null, sent}`.
PC 는 PC 프로필로 저장 (`<사용자 폴더>/profiles/<이름>.json` — 프로필 목록에 바로 보임). 프리셋에 `recipe`(§3.1 과 같은 모양)가 있으면 측정·타겟·AutoEQ·취향·개인화까지 그대로 옮기고, 없으면 `filters` 를 기기 보정 필터로. 덮어쓸 때 PC 쪽 크로스피드 설정은 그대로 둠. (예전 버전의 `phone_presets/` 폴더는 처음 실행 때 프로필 폴더로 옮김)
PC 프로필(측정·AutoEQ·개인화 단계)은 건드리지 않음 — 폰 값은 단계가 합쳐진 최종 필터라 되돌려 나눌 수 없어서.

- 보정값은 '폰으로 보정값 보내기' 창이 열려 있을 때만 줌 (리모컨만 켜져 있으면 `bundle` · `ir` · `upload` 는 403 `{error:"closed"}`), 묶음은 창을 연 시점의 보정값 (PC 에서 고치면 창을 다시 열기)
- 앱은 `created` 가 같으면 이미 받은 것으로 보고 '최신이에요' 표시

### 2.4 리모컨 (PC v2.2.0+ · 폰 v1.4.0+)
PC ⚙ 설정 → 폰 앱 → '폰 리모컨 허용'을 켜면 (처음엔 꺼짐) 창을 안 열어도 같은 서버가 늘 떠 있음. 토큰 · 찾기는 위와 같음. 꺼져 있으면 `/v1/remote` 는 403, 리모컨을 모르는 예전 PC 는 404.

| 경로 | 내용 |
|---|---|
| `GET /v1/remote` | `{version:1, now, wait, volume, modes}` — 폰이 화면을 보는 동안 1초마다 |
| `GET /v1/remote/cover` | 지금 곡의 그림 (`now.cover` 이름표가 바뀌면 다시 받음. 없으면 404) |
| `POST /v1/remote` | `{do, value}` → 바뀐 뒤의 상태 (위와 같은 모양). 이상한 값 400 |

- `now`: `{title, artist, playing, pos, duration, rate, can_seek, can_prev, can_next, can_toggle, shuffle, can_shuffle, repeat, repeats, cover}` (`repeat` = off · all · one, `repeats` = 고를 수 있는 것 — 앱이 반복을 모르면 off · one, 아예 안 되면 빈 목록. 초, `duration` 0 = 모름), 재생 중인 앱이 없으면 null. `wait`: 막 켜서 아직 모름
- `volume`: `{level: 0~100, mute, device}` — Windows 볼륨. 지금 소리가 나는 장치 (못 읽으면 null)
- `modes`: `{where, on, list:[{id, name}]}` — 듣는 장치의 모드 (단축키 Ctrl+Alt+1~9 와 같은 것)
- `do`: `toggle` · `prev` · `next` · `seek`(초) · `shuffle`(true/false) · `repeat`(off/all/one) · `volume`(0~100) · `mute`(true/false) · `mode`(모드 id)

## 3. 묶음 JSON (`format: "ddalkkak-mobile"`, `version: 1`)

```jsonc
{
  "format": "ddalkkak-mobile", "version": 1, "app_version": "1.2.0",
  "created": "2026-11-30T14:47:18+00:00",
  "profile": {"name": "IE200 + 폼팁", "kind": "IEM", "target": "Harman 2025 MoA Average"},
  "peq": {"preamp": -4.0, "filters": [{"type": "PK", "fc": 3000.0, "gain": -3.0, "q": 1.4}, ...]},
  "balance": null | {
    "bands": {"1k": 1.0, "3k": -1.0},            // 맞춘 대역만. + = 오른쪽을 더 크게
    "band_hz": {"1k": 1000, "250": 250, "500": 500, "700": 700, "2k": 2000, "3k": 3000, "4k": 4000, "6k": 6000, "8k": 8000, "10k": 10000},
    "fit": {"fc": [500, 700, 1500, 2000, 3000, 4000, 6000, 8000, 10000, 13000], "q": 1.4, "shelf": {"fc": 300, "q": 0.7}},
    "L": {"preamp": -1.0, "filters": [...]},      // PC 피팅 결과 (그대로 써도 됨)
    "R": {"preamp": 0.0, "filters": [...]}
  },
  "graph": {"freq": [241개, 20Hz~20kHz 로그], "measurement": [...]|null, "target": [...]|null, "result": [...]|null},
  "bypass_match_db": -4.18,
  "convolution": [{"rate": 44100, "path": "/v1/ir/44100.wav", "preamp": -4.0, "taps": 8192, "channels": 2}, ...]
}
```
- `type`: `PK` · `LSC` · `HSC` (EqualizerAPO 와 같은 RBJ 정의, §4.1). 값은 EqualizerAPO txt 에 적히는 반올림 값과 같음
- 필터 순서 = 적용 순서 (곱이라 응답엔 영향 없음)
- 최종 소리 = `peq.preamp` + `peq.filters` + (채널별) `balance.L/R`
- `graph.result` 는 PC 계산값. 폰에서 필터를 고치면 `measurement + 응답(새 필터)` 로 다시 그림
- IR 에는 PEQ·좌우·프리앰프가 다 들어 있음 → 컨볼루션 모드에선 PEQ 를 따로 걸지 않음
- 크로스피드·리버브는 묶음에 **없음** (PC v1.3.1+): 측정과 무관한 고정 필터라 폰 앱에 같은 모델을 내장하고 앱에서 따로 켜고 양을 조절
  - 내장 파일: `docs/mobile/spatial_builtin.json` + `golden_room_L/R.wav` → 폰 `app/src/main/assets/spatial/` (`tools/make_mobile_golden.py` 가 만듦)
  - 크로스피드 IIR: 채널마다 `c = center(x)` (게인 + 바이쿼드), `왼쪽 = ipsi(c_L) + contra(c_R 를 round(delay_us·fs/1e6) 샘플 지연)`,
    오른쪽은 거꾸로. 폰에선 컨볼루션(재생 캡처) 경로에서 IR(PEQ·좌우·프리앰프) 앞에. 프리앰프는 headroom 만큼 더 내림 (PC 와 같음).
    맨 끝 리미터(-1 dBFS)는 안전장치로만
  - 리버브 = PC `reverb_paths` 와 같은 식: 100% 방 IR × 10^(−(drr−9)/20), 1/3 옥타브 파워로 음색 맞춤 최소 위상 FIR,
    `fix*(D+R) − D` 를 크로스피드 출력에 더함. 기준값: `golden.json` 의 `reverb` (양 30%) → `golden_reverb30_*.wav`
  - v1.3.0 PC 는 크로스피드를 켜면 `spatial` 키를 보냈음 — 폰 앱은 무시

### 3.1 `recipe` — 만드는 법 (PC v1.3.1+, 가산적. 없으면 예전처럼 필터만)

폰이 PC 프로필을 받은 뒤 **폰에서 개인화·취향·AutoEQ 를 다시** 할 수 있게, 최종 필터를 만든 재료를 같이 보냄.
폰은 `app/state.py` 와 같은 식으로 최종 필터를 다시 계산함 (기준값: `golden_phone.json`, `tools/make_phone_golden.py`).

```jsonc
"recipe": {
  "version": 1,
  "target": {"rig": "5128", "kind": "IEM", "name": "Harman 2025 MoA Average", "is_df": true, "is_moa": true,
             "preset": {"bass": 5.6, "treble": -1.8, "mid": 0.0}, "curve": [GRID 480점, 높이 맞춘 기준 곡선]},
  "measurement": {"channels": [[GRID 480점], ...], "pick": -1, "source": "Squiglink · ..."},   // pick -1 = 평균
  "tilt": 0.0, "points": [[Hz, dB], ...],                   // 적용된 점 편집
  "autoeq": {"f_lo": 20, "f_hi": 8000, "g_lo": -12, "g_hi": 12, "q_lo": 0.5, "q_hi": 3.0, "n_filters": 10},
  "device_fit": [{"type": "LSC", "fc": 105.3, "gain": 4.1, "q": 0.7}, ...] | null,   // 반올림 안 한 기기 보정 (끈 필터는 "enabled": false)
  "fit_pref_bass": 0.0,                                     // 기기 보정을 맞출 때의 취향 저음 차이
  "pref": {"bass": 5.6, "treble": -1.8, "mid": 0.0},        // DF 대비 (선보정 = MoA 계열이면 MoA 평균)
  "group_result": "..." | null,
  "ear": {"gains": {"3.5k": -1.5, "6k": 2.0}, "fc": {"8k": 7500}, "uncertain": [...], "notches": [...],
          "log": {...} | null, "off": false},               // off = 다른 기기 측정 타겟이라 개인화 빼기
  "df": [GRID 480점] | null                                  // 이 장비·종류의 DF (개인화 크기 예측용)
}
```
- GRID = 20Hz·2^(k/48), k = 0…479 (`app/core/fr.py`)
- 최종 필터 = 기기 보정(`device_fit`) → 취향 차이(`pref` − 선보정 셸프, 저음 LSC 164/0.4 · 고음 HSC 4304/0.41 · 3k PK Q2)
  → 개인화(`ear`, 고역 합계 제한) — 취향·개인화 중 같은 필터는 합침 (`export.final_filters`)
- 기기 보정 타겟 = `curve` + 틸트 + 선보정 셸프 + 점 편집. 폰에서 AutoEQ 를 다시 하면 최적화 방식만 다르고(범위 안 LM) 같은 규칙

## 4. 계산 (PC 와 같게)

기준값: `docs/mobile/golden.json` (`python tools/make_mobile_golden.py` 로 다시 만듦). 앱 단위 테스트가 이 파일로 비교.

### 4.1 바이쿼드 (fs = 48000)
`A = 10^(gain/40)`, `w0 = 2π·min(fc, 0.49·fs)/fs`, `alpha = sin(w0)/(2q)` — RBJ Audio EQ Cookbook
(PK / lowShelf / highShelf, 셸프는 `2·√A·alpha` 항). 코드: `app/core/filters.py`. 허용 오차 0.01dB.

### 4.2 프리앰프
`10Hz` 부터 1/48 옥타브로 22kHz 까지(`preamp_grid`) 체인 응답의 최대값 `peak`.
`peak ≤ 0` 이면 0, 아니면 `-ceil(peak·10)/10` (0.1dB 단위 내림). 필터를 고칠 때마다 다시 계산.
클리핑 경고: 사용자가 프리앰프를 직접 올려서 `preamp + peak > 0` 이면 경고.

### 4.3 꺼짐 비교 음량 맞춤
`L = 10·log10( mean_ch Σ w(f)·10^((H_ch(f)+preamp)/10) / Σ w(f) )` (EQ 를 켠 소리가 원음보다 몇 dB 큰지)
- `f`: 20Hz~20kHz 로그 간격 481점, `H_ch`: PEQ + 그 채널의 밸런스 응답(dB)
- `w(f)` = K-가중(BS.1770, 48kHz 계수) 크기² × 음악 평균 스펙트럼 `10^(m/10)`,
  `m = -3·log2(max(f/1000,1)) - 6·log2(max(50/f,1))` (dB, 핑크 기준)
- 비교할 때: EQ 쪽 게인 `min(0, -L)`, 꺼짐 쪽 게인 `min(0, L)` → 큰 쪽을 낮춰 맞춤 (부스트 없음)
- `bypass_match_db` 는 PC 가 계산한 `L` (필터를 안 고쳤으면 그대로 써도 됨)

### 4.4 좌우 밸런스 (폰에서 다시 맞출 때)
1. 슬라이더 시작값 = `balance.bands` (없는 대역은 이웃 값 사이 — 아래 차이 곡선 값)
2. 고친 값으로 `bands` 를 덮어씀 (필터를 덧붙이지 않음)
3. 차이 곡선 `d(f)` (R−L, dB): 1k 와 맞춘 대역 점들을 주파수 순으로 정렬해 로그 주파수로 직선 보간, 범위 밖은 끝 값.
   10k~16k 에서 1k 값으로 서서히 돌아감: `w = clip(ln(f/10000)/ln(16000/10000), 0, 1)`, `d = y·(1−w) + v1k·w`
4. 큰 쪽을 깎기: `cutL = −max(d,0)`, `cutR = −max(−d,0)`
5. 채널마다: 프리앰프 = 1kHz 에서의 cut 값, 나머지 `cut − pre` 를 저음 셸프 하나(LSC `fit.shelf`) + `fit.fc` 위치 PK(Q `fit.q`)
   게인으로 최소제곱 (40Hz~14kHz, 30Hz~18kHz 로그 320점 중, 릿지 0.02, 3번 반복). `|gain| < 0.1` 은 버림
6. 양쪽 응답 최대가 0dB 를 넘으면 그만큼 두 채널 프리앰프를 같이 내림
- 코드: `app/core/balance.py`. 피팅은 PC 와 정확히 같지 않아도 `d(f)` 와의 오차가 0.7dB 안이면 됨 (golden 의 `fit_error_max_db` 참고)
- 슬라이더 ±4dB, 0.5 단위, 3dB 넘으면 '착용 확인 → 청력 검사 추천' 경고. 대역(맞추는 순서): 자세히 1k·250·500·700·2k·3k·4k·6k·8k / +10k(선택) / 빠르게 1k·500·4k·8k.
  2026-12-18 전 PC 는 저역 대역이 없었음 → 예전 프로필은 1k 값이 저역까지 그대로 (같은 계산으로 자연히 그렇게 됨).
  예전 폰 앱은 모르는 대역(250·500·700)을 무시하지만 고치지 않으면 PC 피팅 결과(L·R)를 그대로 써서 소리는 같음

### 4.5 DynamicsProcessing 에 넣기
- 엔진(AOSP DPFrequency): 처리 단위 N = (frameMs × fs/1000) 이상의 2의 거듭제곱, 50% 겹침, √Hann 분석·합성.
  주파수 칸(간격 fs/N)마다 대역 게인을 **계단**으로 곱함. 대역 b 의 칸 = 앞 대역 끝+1 ~ round(cutoff_b × N / fs)
- 그래서 대역을 그 칸에 맞춰 배치 (최대 128대역: 저음은 칸마다 하나, 위쪽은 로그로 묶음),
  게인 = 그 대역이 덮는 칸들의 (로그) 가운데 주파수에서 PEQ 응답. 프리앰프는 `inputGain`
- 처리 단위 기본 20ms (N=1024, 46.9Hz 간격). 재현 계산 결과 (저음 셸프 +8dB 최대 오차): 10ms 1.1 / 20ms 0.3 / 40ms 0.1 dB.
  예전 배치(96대역 로그, 가운데 주파수)는 10ms 에서 3.3dB 였음. 날카로운 저음 피크(Q2 이상)는 85ms 가 돼야 0.5dB 안
- 앱의 'EQ 정확도'는 이 엔진 동작을 그대로 계산해서 보여 줌 (폰에서 EQ 뒤 출력을 직접 잴 방법이 없음:
  Visualizer 는 효과 앞 소리, 재생 캡처도 효과 앞 소리)
- 정확히 같아야 하면 컨볼루션 모드: 재생 캡처 → 폰에서 만든 IR(PEQ+좌우+프리앰프, PC impulse_response 와 같은 방식)로
  균일 분할 FFT 컨볼루션 → 다시 재생. 원래 소리는 그 세션에 DynamicsProcessing 입력 게인 -100dB 로 음소거

## 5. 보안
- 같은 망 안에서만, 창이 열려 있을 때만 (리모컨을 켜면 리모컨만 늘), GET 은 읽기 전용, 토큰 비교는 상수 시간
- 토큰은 PC 설정(`settings.json` 의 `phone_link`)과 폰 앱 저장소에만. '페어링 초기화'로 폐기
- 평문 HTTP (사설망 전제). network security config 는 IP 대역 단위 허용이 안 돼서 앱 전체 cleartext 를 허용하되, 코드에서 사설 IPv4(10/8 · 172.16/12 · 192.168/16)가 아닌 주소로는 요청하지 않게 막음
