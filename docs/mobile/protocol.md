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
| IR 샘플레이트 | 출력 레이트와 같은 IR 사용. 44.1k·48k 는 PC 가 보냄, 그 밖(USB DAC 96k 등)은 48k IR 을 리샘플링 |
| 좌우 밸런스 | 폰에서도 맞춤. 필터를 덧붙이지 않고 **같은 대역 값을 고쳐 쓰고 다시 피팅** (§4.4). 화면에 'PC 값 / 폰에서 고침' 표시 |
| 노멀라이즈 | 안 함 (곡 간 실시간 맞춤은 셈여림을 망치기 쉽고, 프로필 간 맞춤은 프리앰프를 크게 낮춘 프리셋이 있으면 오히려 해로움) |
| PC 연동 | QR 페어링 + 같은 와이파이 (§2) |

## 2. 연동

### 2.1 QR (처음 한 번)
PC 내보내기 탭 → '📱 폰으로 보내기…' 창의 QR:
```
ddeq://pair?v=1&id=<pc_id>&t=<token>&p=<port>&h=<ip1>,<ip2>&n=<pc_name>
```
- `id`: PC 식별자(hex 12자), `t`: 비밀 토큰(URL 인코딩), `p`: HTTP 포트(보통 47811), `h`: PC 의 사설망 IPv4 (기본 경로 쪽이 앞), `n`: PC 이름
- 앱은 `h` 의 주소를 차례로 `/v1/info` 로 시도해서 되는 주소를 씀
- 앱은 `{id, token, name, 마지막 ip, 마지막 port}` 를 저장 (= 페어링)

### 2.2 다시 받기 (QR 없이)
PC 에서 '폰으로 보내기' 창이 열려 있으면:
1. 마지막 ip:port 로 `/v1/info` 시도
2. 실패하면 UDP 브로드캐스트 `255.255.255.255:47810` 로 `DDEQ_DISCOVER <pc_id>` (ASCII)
3. 그 PC 가 `DDEQ_HERE <pc_id> <port>` 로 답함 → 보낸 주소가 PC IP
4. 안 되면 'QR 다시 찍기' 안내

PC 에서 '페어링 초기화'를 하면 id·토큰이 바뀌어서 예전 페어링은 401/무응답 → 앱은 QR 을 다시 찍으라고 안내.

### 2.3 HTTP
모든 요청에 `Authorization: Bearer <token>` (GET 은 `?t=<token>` 도 됨). 틀리면 401.

| 경로 | 내용 |
|---|---|
| `GET /v1/info` | `{format:"ddalkkak-link", version:1, pc_id, pc_name, profile:{name,kind,target}, created}` |
| `GET /v1/bundle` | 묶음 JSON (§3) |
| `GET /v1/ir/<rate>.wav` | IR (32bit float 스테레오 WAV). 경로는 묶음의 `convolution[].path` |
| `POST /v1/upload[?overwrite=1]` | 폰 → PC 프리셋 (아래). 200 `{ok, name, overwritten}` · 같은 이름이 있으면 409 (폰이 덮어쓰기/새 이름을 물어봄) · 형식 오류 400 · 256KB 넘으면 413 |

폰 프리셋 JSON: `{format:"ddalkkak-phone-preset", version:1, name, source:{pc_id, pc_profile}|null, preamp,
filters:[{type,fc,gain,q,enabled}], channels:{L:{preamp,filters}, R:{...}}|null, balance:{1k:..}|null, sent}`.
PC 는 `<사용자 폴더>/phone_presets/<이름>.json` 과 `<이름> ParametricEQ.txt`(EqualizerAPO, 프리앰프는 PC 규칙으로 다시 계산)로 저장.
PC 프로필(측정·AutoEQ·개인화 단계)은 건드리지 않음 — 폰 값은 단계가 합쳐진 최종 필터라 되돌려 나눌 수 없어서.

- 서버는 창이 열려 있을 때만 켜지고, 묶음은 창을 연 시점의 보정값 (PC 에서 고치면 창을 다시 열기)
- 앱은 `created` 가 같으면 이미 받은 것으로 보고 '최신이에요' 표시

## 3. 묶음 JSON (`format: "ddalkkak-mobile"`, `version: 1`)

```jsonc
{
  "format": "ddalkkak-mobile", "version": 1, "app_version": "1.2.0",
  "created": "2026-11-30T14:47:18+00:00",
  "profile": {"name": "IE200 + 폼팁", "kind": "IEM", "target": "Harman 2025 MoA Average"},
  "peq": {"preamp": -4.0, "filters": [{"type": "PK", "fc": 3000.0, "gain": -3.0, "q": 1.4}, ...]},
  "balance": null | {
    "bands": {"1k": 1.0, "3k": -1.0},            // 맞춘 대역만. + = 오른쪽을 더 크게
    "band_hz": {"1k": 1000, "2k": 2000, "3k": 3000, "4k": 4000, "6k": 6000, "8k": 8000, "10k": 10000},
    "fit": {"fc": [1500, 2000, 3000, 4000, 6000, 8000, 10000, 13000], "q": 1.4},
    "L": {"preamp": -1.0, "filters": [...]},      // PC 피팅 결과 (그대로 써도 됨)
    "R": {"preamp": 0.0, "filters": [...]}
  },
  "graph": {"freq": [241개, 20Hz~20kHz 로그], "measurement": [...]|null, "target": [...]|null, "result": [...]|null},
  "bypass_match_db": -4.18,
  "convolution": [{"rate": 44100, "path": "/v1/ir/44100.wav", "preamp": -4.0, "taps": 8192, "channels": 2}, ...],
  "spatial": null | {                                // HRTF 크로스피드를 켰을 때만 (없으면 키 자체가 없음)
    "angle": 30.0, "delay_us": 295.6, "headroom_db": 3.4,
    "center": {"gain_db": -6.1, "filters": [{"type": "HSC", "fc": 7359.0, "gain": 10.2, "q": 1.19}, ...]},
    "ipsi":   {"gain_db": 0.0,  "filters": [...]},
    "contra": {"gain_db": -0.1, "filters": [...]},
    "preamp": -8.4,                                  // 크로스피드 IIR 을 쓸 때 peq.preamp 대신 쓰는 값
    "room": false,                                   // PC 에서 리버브를 켰는지 (아래 4채널 IR 에 들어 있음)
    "reverb": {"rate": 48000, "taps": 19200, "headroom_db": 3.8, "preamp": -8.8,   // 리버브 켤 때 쓰는 프리앰프
               "from_L": "/v1/ir/reverb/48000_L.wav", "from_R": "/v1/ir/reverb/48000_R.wav",
               "amount": 50,                                // PC 에서 정한 양 % (from_L/R 은 이 양으로 구운 것)
               "room": {"rate": 48000, "taps": 19200, "drr_db": 9.0, "drr_span_db": 12.0,   // 양 100% 방 IR (폰이 양 조절)
                        "from_L": "/v1/ir/room/48000_L.wav", "from_R": "/v1/ir/room/48000_R.wav"},
               "headroom_table": [[0, 3.53], [10, 3.53], ..., [100, 3.53]]},   // 양 % → headroom_db
    "convolution": [{"rate": 48000, "path": "/v1/ir/spatial/48000.wav", "preamp": -6.0, "taps": 16384,
                     "channels": 4, "order": ["LL", "LR", "RL", "RR"]}, ...]
  }
}
```
- `type`: `PK` · `LSC` · `HSC` (EqualizerAPO 와 같은 RBJ 정의, §4.1). 값은 EqualizerAPO txt 에 적히는 반올림 값과 같음
- 필터 순서 = 적용 순서 (곱이라 응답엔 영향 없음)
- 최종 소리 = `peq.preamp` + `peq.filters` + (채널별) `balance.L/R`
- `graph.result` 는 PC 계산값. 폰에서 필터를 고치면 `measurement + 응답(새 필터)` 로 다시 그림
- IR 에는 PEQ·좌우·프리앰프가 다 들어 있음 → 컨볼루션 모드에선 PEQ 를 따로 걸지 않음
- `spatial` (HRTF 크로스피드, 좌우를 섞어서 DynamicsProcessing 으로는 못 함 → 재생 캡처 경로에서 처리):
  - IIR: 채널마다 `c = center(x)` (게인 + 바이쿼드), `왼쪽 = ipsi(c_L) + contra(c_R 를 round(delay_us·fs/1e6) 샘플 지연)`,
    오른쪽은 거꾸로. 그다음 PEQ(`spatial.preamp` 사용) → 좌우 밸런스. 바이쿼드는 §4.1 과 같은 정의
  - 4채널 IR: `출력L = LL*입력L + RL*입력R`, `출력R = LR*입력L + RR*입력R`. 크로스피드·리버브(켰으면)·PEQ·좌우·프리앰프 다 포함
  - 리버브 (폰에서 켜고 끔): `from_L` = 입력 L 이 출력 L·R 로 가는 FIR(스테레오 WAV), `from_R` 도 같음. 원래 입력에 컨볼루션해서
    크로스피드 IIR 출력에 **더함** (= 음색 맞춤 × (크로스피드 + 방 울림)). 그다음 PEQ(`reverb.preamp`) → 좌우
  - 리버브 양 조절 (`reverb.room` 이 있을 때, PC v1.3.1+): 폰이 `from_L/R` 대신 직접 계산. PC `reverb_paths` 와 같은 식
    1. `room.from_L/R` = 양 100% 방 IR `R100[s][e]` (스피커 s → 귀 e, 직접음 제외, 스테레오 WAV = 귀 L/R)
    2. 양 a% → `drr = drr_db + drr_span_db·(1 − a/100)`, `R = 10^(−(drr − drr_db)/20) · R100` (a = 0 이면 리버브 끔)
    3. `D[s][e]` = 크로스피드 IIR 의 임펄스 응답 (길이 = taps)
    4. 음색 맞춤: `nfft = 2^ceil(log2(2·taps))`, `P(f) = mean_e(|FFT R[L][e]|² + |FFT R[R][e]|²)`,
       GRID(20Hz·2^(k/48), k = 1…479) 마다 `[f·2^(−1/6), f·2^(1/6))` 칸 평균 `p_g` → `fix_db = −10·log10(1 + p_g)`
    5. `fix` = `fix_db`(로그 주파수 보간)의 최소 위상 FIR: nfft 16384 켑스트럼, 1024 탭, 끝 128 탭 반 Hann
    6. `out[s][e] = (fix * (D + R))[:taps] − D`, 끝 taps/16 반 Hann → 이게 `from_L/R` 자리 (크로스피드 출력에 더함)
    - 프리앰프: `headroom_table` 을 양으로 보간 (사이 값은 두 점 중 큰 값)
    - 기준값: `golden.json` 의 `reverb` + `golden_room_*.wav` → `golden_reverb30_*.wav` (양 30%)
  - 이 키가 없으면 예전처럼 (PEQ 또는 2채널 IR)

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
3. 차이 곡선 `d(f)` (R−L, dB): 1k 와 맞춘 대역 점들을 로그 주파수로 직선 보간, 범위 밖은 끝 값.
   10k~16k 에서 1k 값으로 서서히 돌아감: `w = clip(ln(f/10000)/ln(16000/10000), 0, 1)`, `d = y·(1−w) + v1k·w`
4. 큰 쪽을 깎기: `cutL = −max(d,0)`, `cutR = −max(−d,0)`
5. 채널마다: 프리앰프 = 1kHz 에서의 cut 값, 나머지 `cut − pre` 를 `fit.fc` 위치 PK(Q `fit.q`) 게인으로
   최소제곱 (700Hz~14kHz, 300Hz~18kHz 로그 240점 중, 릿지 0.02, 3번 반복). `|gain| < 0.1` 은 버림
6. 양쪽 응답 최대가 0dB 를 넘으면 그만큼 두 채널 프리앰프를 같이 내림
- 코드: `app/core/balance.py`. 피팅은 PC 와 정확히 같지 않아도 `d(f)` 와의 오차가 0.7dB 안이면 됨 (golden 의 `fit_error_max_db` 참고)
- 슬라이더 ±4dB, 0.5 단위, 3dB 넘으면 '착용 확인 → 청력 검사 추천' 경고. 대역: 자세히 1k·2k·3k·4k·6k·8k / +10k(선택) / 빠르게 1k·4k·8k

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
- 같은 망 안에서만, 창이 열려 있을 때만, 읽기 전용 GET, 토큰 비교는 상수 시간
- 토큰은 PC 설정(`settings.json` 의 `phone_link`)과 폰 앱 저장소에만. '페어링 초기화'로 폐기
- 평문 HTTP (사설망 전제). network security config 는 IP 대역 단위 허용이 안 돼서 앱 전체 cleartext 를 허용하되, 코드에서 사설 IPv4(10/8 · 172.16/12 · 192.168/16)가 아닌 주소로는 요청하지 않게 막음
