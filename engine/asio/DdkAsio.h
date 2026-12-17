// SPDX-License-Identifier: GPL-3.0-or-later
// 원래 ASIO 드라이버를 감싸 출력에 딸깍EQ 엔진을 거는 드라이버. 설명은 README.md.
#pragma once

#include <windows.h>
#include <unknwn.h>

#include "../third_party/asio/iasiodrv.h"

#include <string>

namespace ddk
{
// real 을 감쌈 (참조를 하나 가져감). id = 앱의 장치 id "{guid}", name = 원래 드라이버 이름.
// real 이 없으면 init 때 target 으로 만듦.
IASIO* WrapAsio(IASIO* real, const CLSID& target, const std::wstring& id, const std::wstring& name);
}  // namespace ddk
