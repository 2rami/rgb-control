# KasaDesk 조명 연결

RGB Control 트레이가 실행 중인 PC에서 `python kasadesk_bridge.py install`을 실행한다.
브리지는 사용자 홈의 `.kasadesk-rgb/bridge.py`에 설치된다. 웹 대시보드는 기존 루프백 주소를 사용한다.

KasaDesk 컴퓨터에서 이 PC에 로그인할 수 있는 OpenSSH 별칭과 명부의 카사넷 ID를 준비하고
KasaDesk 저장소의 `python3 scripts/pair-rgb.py SSH별칭 카사넷ID`를 실행한다. 재시작한 KasaDesk 방에서
조명 패널을 열거나 Y60의 팬을 클릭하면 해당 자리의 조명을 조작할 수 있다.

SSH 표준 입력·출력으로 상태 조회와 여섯 팬·스피커의 색 지정·해제를 전달한다. 페어링 토큰은 SSH 채널 안에서 전달하며,
호스트는 토큰 해시를 사용자 홈의 `.kasadesk-rgb/grants`에 저장한다. 해당 해시 파일을 지우면 그 토큰은 다음 요청부터 거절된다.
팬 RPM은 연결된 허브 포트 측정값이며 팬 색은 안쪽·바깥쪽 링에서 각각 가운데 LED 한 개를 읽는다. 이전 대시보드에 연결하면 고정 색과 채널 대표색을 사용한다.

## 스피커

상태 조회(`op: "snapshot"`)의 응답에 `speaker`가 있다.

```json
"speaker": {"present": true, "color": "98bedb", "fixed": null}
```

- `present`: 스피커(Logitech G560)가 붙어 있는가. 없으면 `false`.
- `color`: 지금 스피커에 나가는 색. 스피커가 받았다고 대답한 색이며 네 구역이 서로 다르면 평균이다.
  스피커가 없거나, 대시보드가 손을 뗐거나, 다른 프로그램이 최근 10초 안에 조명을 덮었으면 `null`.
- `fixed`: 고정한 색. 고정하지 않았으면 `null`(팬을 따라간다). 끄기는 `"000000"` 고정이다.

색 지정(`op: "color"`)은 `spot`에 `"speaker"`도 받는다. `color`가 `"rrggbb"`면 그 색으로 고정하고 `null`이면 해제한다.

```json
{"v": 1, "token": "...", "op": "color", "spot": "speaker", "color": "ff8800"}
```

이전 대시보드(스피커 상태를 내보내지 않는 판)에 연결하면 `present`는 조명 장치 목록으로 판단하고 `color`는 `null`이다.
고정과 해제는 이전 대시보드에서도 저장된다.
