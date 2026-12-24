# 딸깍EQ 엔진 — EqualizerAPO 설정 문법 호환 메모

딸깍EQ 엔진은 EqualizerAPO(및 EqualizerAPO-XT)의 `config.txt` 문법을 그대로 읽는다.
이 문서는 공개 설정 레퍼런스(XT 위키)와, 문서가 애매한 곳은 동작 확인으로 정한 **규칙**만 적는다.
엔진 코드는 이 문서를 보고 독자적으로 쓴다 (다른 구현의 코드를 옮기지 않음).

## 줄 형식
- `명령: 인자`. 명령 이름은 대소문자 구분 (`Preamp` O, `preamp` X). 모르는 명령·`#` 주석은 조용히 무시.
- `Filter 3:` 처럼 명령 뒤 번호는 무시.
- 파일 인코딩: UTF-8(BOM 있든 없든) → 아니면 시스템 ANSI 코드 페이지.
- 줄 앞뒤 공백 무시 (If 블록 들여쓰기 허용).

## 제어
| 명령 | 규칙 |
|---|---|
| `Device: 패턴; 패턴` | 패턴 = 공백으로 나눈 단어들이 모두 `"연결이름 장치이름 {GUID}"` 안에 있어야 함 (대소문자 무시). `{` 가 든 단어만 GUID 포함 문자열과 비교, 나머지는 GUID 뺀 문자열과 비교. `all` 은 항상 맞음. 안 맞으면 다음 `Device` 전까지 모든 줄 무시. `If` 안에 있어도 `Device` 는 항상 처리됨. |
| `Stage: a b` | `pre-mix`, `post-mix`, `capture`. 처음 값은 `post-mix capture`. |
| `If/ElseIf/Else/EndIf` | 중첩 가능. 파일마다 따로 — 파일이 끝날 때 열린 If 는 닫힘. |
| `Eval:` · 백틱 식 | 첫 백틱부터 다음 백틱까지를 식 값의 문자열로 바꿈. `Device`·`If`·`ElseIf` 에는 백틱 안 씀. |
| `Include: 파일` | 상대 경로는 그 줄이 있는 파일 기준. 따옴표·`%ENV%` 허용. 중첩 100 단계까지. Device/Stage/Channel 상태는 파일 경계를 넘어 이어짐. |
| `Channel: …` | 이름 또는 1부터 세는 번호. `all` = 장치의 모든 채널. 이름은 스피커 마스크 비트 순서: L R C LFE RL RR (FLC FRC 는 번호만) RC SL SR TC TFL TFC TFR TRL TRC TRR. 없는 이름이면 SL↔RL, SR↔RR, SUB→LFE 로 한 번 더 찾음. 가상 채널 이름도 선택 가능. |
| `NewChannel: A B` | 가상 채널 생성(대문자로) + 현재 선택에 추가. |

## 필터
| 명령 | 규칙 |
|---|---|
| `Preamp: x dB` | 선택 채널 게인. 여러 번이면 dB 합. |
| `Filter: ON 종류 …` | 종류: PK/PEQ/Modal(피킹), LP/LPQ, HP/HPQ, BP, LS/LSC, HS/HSC, NO, AP, IIR. `OFF` 줄은 무시. |
| ┗ 매개변수 | `Fc <f> Hz`, `Gain <g> dB`, `Q <q>`, `BW Oct <bw>`, 셸프 기울기 `<s> dB` (종류 바로 뒤), AP `Order 1|2`. |
| ┗ 기본값 | Q 없음: LP/HP/BP → 0.7071, NO → 30, 셸프 → S=0.9, PK/AP → 오류. |
| ┗ 셸프 | 기울기 dB → S = dB/12. 이름이 `C` 로 끝나지 않고(LS/HS) 기울기·Q 를 줬으면 Fc 는 **모서리 주파수** → 중심으로 옮김: `f *= 10^(|g|/80/S)` (LS), `f /= …` (HS). Q 로 줬으면 S = 1/((1/Q²−2)/(A+1/A)+1). 셸프에 BW 는 무시. 아무것도 안 준 LS/HS 는 중심 주파수, S=0.9. |
| ┗ 계수 | RBJ cookbook. A = 10^(g/40). alpha: Q → sin(w0)/(2Q); S → sin(w0)/2·√((A+1/A)(1/S−1)+2); BW → sin(w0)·sinh(ln2/2·BW·w0/sin(w0)). |
| ┗ 불안정 | 계수가 무한/불안정이면 그 필터는 통과(소리 그대로). |
| `Filter: ON IIR Order m Coefficients b0..bm a0..am` | 계수 2(m+1)개. |
| `Delay: t ms` / `n samples` | 샘플 = round(fs·t/1000) (0.5 올림), 최소 1 샘플. |
| `Copy: T=f*S+…` | 모든 대입은 줄 앞 시점의 신호를 읽음. 계수는 숫자 또는 `-6dB`. `0` 과 소수점 있는 수는 상수, 소수점 없는 정수는 채널 번호. 없는 대상 이름은 가상 채널 생성. |
| `GraphicEQ: f g; …` | 로그 주파수축에서 dB 선형 보간, 범위 밖은 끝값 유지. 16384 탭 **최소위상 FIR** (켑스트럼, 끝 1/8 반쪽 해닝). 구현됨 (`core/Convolver.cpp`). |
| `Convolution: 파일` | WAV (PCM 8/16/24/32, float 32/64, EXTENSIBLE). 파일 채널은 선택 채널에 돌아가며 배정. 끝의 무음(최대치 -140 dB 아래)은 잘라냄. **샘플레이트가 다르면 IR 을 장치 레이트로 바꿔서 씀** (EqualizerAPO 는 안 씀 — 우리 쪽이 관대함; IR 앞에 48 샘플 이상 무음이 없으면 초고역이 조금 틀어짐). 못 읽으면 오류 + 통과. 네트워크 경로 거부. IR 파일도 감시해서 바뀌면 다시 읽음. |
| `MultiConvolution: L=0+0.5*2 R=-6dB*3 파일` / `MultiConvolution: L 파일` | 대상 채널마다 (줄 앞 시점의 자기 신호) ⊛ Σ(계수 × 파일 채널 IR). 계수 문법은 Copy 와 같음(dB 포함). 한 토큰 형식은 파일의 모든 채널 합. `=`·`+` 둘레 공백 허용, 파일 이름은 따옴표 가능. 없는 대상은 가상 채널로 만듦. 파일을 못 읽으면 대상 채널은 **무음**(XT 와 같음), 없는 파일 채널 번호는 무음 + 메모. |
| 컨볼루션 엔진 | 여러 단 분할 overlap-save, **지연 0**. 머리(IR 앞 4B)는 장치 주기 크기 B 의 균일 분할 — 호출 크기가 블록과 달라도 정확(첫 분할만 호출마다 다시 계산). 뒷부분은 2B·8B·… (최대 4096) 단, 각 단은 IR 안 위치 ≥ 지연 2S 라서 계산을 S 샘플에 나눠 함 → 한 호출에 일이 안 몰림. 측정 (2초 스테레오 BRIR 두 번): 10 ms 주기 CPU 2.6 % (99.9 % 블록 0.81 ms), 1.33 ms 주기 2.9 % (0.37 ms), 0.67 ms 주기 3.5 % (0.41 ms). 균일 분할일 때는 1.33 ms 주기에서 32 % 였음. |
| `VSTPlugin: Library "경로" [ChunkData "b64" \| 파라미터 값 ...] [Input L Output L] [InputChannels ..] [OutputChannels ..] [StereoInput 1]` | VST3 (묶음 폴더·안쪽 파일·한 파일 모두). ChunkData = 컴포넌트 상태(base64, JUCE 의 `VC2!` 그대로 넘김). 파라미터는 이름(대소문자 무시) 또는 ID, 0~1. 레이아웃: Auto·Mono·Stereo·4.0·4.1·5.0·5.1·6.1·7.1·7.1.2·7.1.4·13.1. 계약(Input/Output) 없으면 선택한 채널 = 플러그인 입출력. 채우기 목록은 이름 또는 선택 안 번호, `-` = 빈 칸. 지연은 다른 채널에 맞추지 않음(XT 와 같음, 메모로 알림). 불러오기 실패·처리 중 예외 → 그 단계만 통과 + 오류. 첫 엔진이 1.5초 넘게 걸리면 소리는 통과로 먼저 시작. VST2 도 같은 문법 (자체 ABI 정의, ChunkData = effGetChunk 뱅크 0, 파라미터는 이름 또는 번호). |
| `VitalDSP` | 우리 명령 (EqualizerAPO 에는 없음 — 거기서는 무시됨). `Process 50 Bass -30 BassComp 0 MidHi 2000 LCFreq 8000 LCGain 0 Expander 0 Harmonics 0 Gain 0.5`, 끌 때만 `MidHiOn 0` · `BassOn 0`, Drive 와 Bass Comp 를 같이 쓸 때만 `CompDrive 6`(dB). 뜻은 `engine/core/Vital.h`. |
| `LoudnessCorrection` | `State 1 ReferenceLevel 80 ReferenceOffset -12 Attenuation 1`. 장치 볼륨이 ReferenceOffset dB 일 때 ReferenceLevel phon 으로 들린다고 보고(보정 없음), 볼륨을 낮춘 만큼 등청감 곡선(ISO 226:2003) 차이를 보정. Attenuation(0~1)은 세기. 올리지 않고 나머지를 내림. EqualizerAPO 에서 온 줄(ReferenceLevel 40 미만)은 원본 뜻대로 '청취 위치가 75 dB 가 되는 Windows 볼륨'으로 읽음. 곡선은 독자 구현이라 원본과 같다고 보장하지 않음. |
| `StemSplit` | 우리 명령. `Delay 600 [Auto]` (ms, 100~6500). 맨 앞에서 소리를 늦추고 가상 채널 `VOCL … PNOR`(12개, 네 갈래 모델이면 `GTR` · `PNO` 는 0)를 만듦. `Auto` = 길이를 바꿀 때 바로 끊지 않고 소리가 조용할 때까지 기다림. |
| `KeyShift` | 우리 명령. `Semitones -2` (-12 ~ 12). 고른 채널의 음정을 같이 옮김 (빠르기는 그대로). 늘 1.25 × FFT 크기 + 64 샘플 (48 kHz 에서 0.108초) 늦음 — 0 이면 늦추기만. |
| `Dither` | `Bits 16 [HighPass]` (8~24). TPDF ±1 LSB + 반올림, 0.5초 무음이면 멈춤. 다른 문법은 통과. |

## 식 (Eval)
- 상수: `e pi inputChannelCount outputChannelCount sampleRate deviceName connectionName deviceGuid stage`
- 연산자: `+ - * / ^`, `= += -= *= /=`, `and or xor`, `== != < > <= >=`, `& | << >>`, 문자열 `+`, `(float) (int)`, `? :`, `{…}` 배열, `a[i]`
- 함수: abs sin cos tan sinh cosh tanh ln log log10 exp sqrt min max sum str2dbl strlen tolower toupper sizeof regexSearch regexReplace readRegString readRegDWORD
- readRegString / readRegDWORD 로 읽은 키는 감시함: 값이 바뀌거나 없던 키가 생기면 설정 파일을 안 건드려도 다시 읽음 (RegNotifyChangeKeyValue, 없는 키는 1초마다 확인). 주의: 엔진은 오디오 서비스(LOCAL SERVICE) 안에서 돌아서 HKCU 는 그 계정의 것 — 사용자 설정은 HKLM 에 두는 게 맞음 (EqualizerAPO 와 같음).
- `;` 로 여러 식, 마지막 값이 결과. 변수는 설정을 읽는 동안만 유지.
