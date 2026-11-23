# KasaDesk 조명 연결

RGB Control 트레이가 실행 중인 PC에서 `python kasadesk_bridge.py install`을 실행한다.
브리지는 사용자 홈의 `.kasadesk-rgb/bridge.py`에 설치된다. 웹 대시보드는 기존 루프백 주소를 사용한다.

KasaDesk 컴퓨터에서 이 PC에 로그인할 수 있는 OpenSSH 별칭과 명부의 카사넷 ID를 준비하고
KasaDesk 저장소의 `python3 scripts/pair-rgb.py SSH별칭 카사넷ID`를 실행한다. 재시작한 KasaDesk 방에서
조명 패널을 열거나 Y60의 팬을 클릭하면 해당 자리의 조명을 조작할 수 있다.

SSH 표준 입력·출력으로 상태 조회와 여섯 팬의 색 지정·해제를 전달한다. 페어링 토큰은 SSH 채널 안에서 전달하며,
호스트는 토큰 해시를 사용자 홈의 `.kasadesk-rgb/grants`에 저장한다. 해당 해시 파일을 지우면 그 토큰은 다음 요청부터 거절된다.
팬 RPM은 연결된 허브 포트 측정값이며 팬 색은 안쪽·바깥쪽 링에서 각각 가운데 LED 한 개를 읽는다. 이전 대시보드에 연결하면 고정 색과 채널 대표색을 사용한다.
