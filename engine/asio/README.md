# ASIO 장치 지원 (GPL-3.0-or-later)

이 폴더(`engine/asio`)와 그걸로 만든 `DdkAsio.dll` 은 **GPLv3** 예요. Steinberg ASIO SDK(`engine/third_party/asio`)를
GPLv3 조건으로 써요. 딸깍EQ 전체도 v2 부터 GPLv3 예요.
원문은 `COPYING`, SDK 쪽은 `../third_party/asio/LICENSE.txt`.

## 동작
- 재생 프로그램 → `이름 (DDALKKAK EQ)` 드라이버(`DdkAsio.dll`) → 엔진 → 원래 ASIO 드라이버
- 출력 채널만 처리하고 녹음 입력은 그대로 넘겨요. 버퍼 하나 안에서 끝내서 지연이 늘지 않아요.
- 걸린 블록이 없으면 받은 바이트를 그대로 복사해요 (bit-perfect). DSD 와 big-endian 형식은 처리하지 않고 통과해요.
- 64비트 프로그램만. 설치·제거: `DdkSetup asio-attach <clsid>` / `asio-detach <clsid>`.

ASIO is a trademark and software of Steinberg Media Technologies GmbH.
