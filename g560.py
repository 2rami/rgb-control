"""Logitech G560 스피커 조명. OpenRGB 를 거치지 않고 HID++ 로 직접 쓴다.

OpenRGB 는 장치를 찾을 때 연 HID 통로를 끝까지 쥔다. 스피커가 USB 로 다시 붙으면
그 통로는 죽는데, OpenRGB 서버는 쓰기가 닿지 않아도 그 색을 보낸 것으로 들고 있다.
2026-12-01 에 그렇게 걸렸다 - 스피커가 다시 붙은 뒤로 OpenRGB 명령의 대답이 한 건도
없었고 스피커는 다른 색이었다. 여기서는 통로가 죽으면 다시 열고, 장치의 대답을
받아야 보낸 것으로 친다.

G HUB 는 같이 떠 있어도 된다. 다만 G560 LIGHTSYNC 가 「화면 샘플러」나 「오디오
비주얼라이저」면 G HUB 가 초당 몇 번씩 색을 써서 우리 색을 덮는다. 장치는 누구
명령이든 대답을 모든 통로에 돌리므로, 남의 쓰기를 세어 알린다(rivals).

HID++ 2.0 긴 보고(20바이트): 11 FF <기능 번호> <함수<<4 | 소프트웨어 id> 인자...
  기능 0x8070(색 LED 효과)  함수 3 구역 효과 정하기 (구역, 효과, R, G, B, 2)
                            함수 E 구역 효과 읽기   (구역) -> 구역, 효과, R, G, B, 2
  효과 1 이 고정색이고 여기서는 그것만 쓴다. 끄기도 검정 고정이다.

  python g560.py            구역별 지금 색과, 3초 동안 남이 조명에 쓴 횟수
  python g560.py ff8800     네 구역을 그 색으로 (다른 프로그램이 쓰고 있으면 곧 덮인다)
"""

import sys
import threading
import time
from collections import deque

import hid

VENDOR, PRODUCT = 0x046D, 0x0A78
# 인터페이스 2 의 세 묶음 중 HID++ 긴 보고가 다니는 것. 나머지는 볼륨 키와 전화다.
USAGE_PAGE, USAGE = 0xFF43, 0x0202
REPORT = 20
LONG, DEVICE = 0x11, 0xFF

ROOT, LED_EFFECTS = 0x00, 0x8070
GET_FEATURE, SET_EFFECT, GET_EFFECT = 0x0, 0x3, 0xE
FIXED = 0x01
# 고정 효과의 마지막 인자. G HUB 와 OpenRGB 가 보내는 값이고 장치도 그대로 읽어 준다.
# 뜻은 문서에 없다.
FIXED_TAIL = 0x02

ZONE_NAMES = ("왼쪽 앞", "오른쪽 앞", "왼쪽 뒤", "오른쪽 뒤")
ZONES = len(ZONE_NAMES)

# 대답에 그대로 되돌아오는 표식. 이것으로 내 대답과 남의 대답을 가른다.
# G HUB 는 0xD(2026-12-01 실측), OpenRGB 는 0xA 를 쓴다. 0 은 장치가 스스로 올리는 알림이다.
SWID = 0x7

# 왕복은 5.7ms 였다(2026-12-01 실측 40회).
ACK_SECONDS = 0.1
# 조명과 볼륨이 같은 인터페이스라, G HUB 의 명령이나 볼륨 조작과 겹치면 쓰기가 그 자리에서
# 실패하거나 대답이 안 온다(G HUB 화면 샘플러가 도는 중에 둘 다 걸렸다. 대답 없음은
# 600번에 5번). 보내는 명령은 전부 다시 보내도 결과가 같으므로 그대로 한 번 더 보낸다.
TRIES = 3
WRITE_PAUSE = 0.01
# 못 찾거나 끊긴 뒤 다시 찾는 간격. 찾을 때마다 HID 목록을 훑는다(160ms).
RETRY_SECONDS = 10.0
# 보낼 것이 없어도 이 간격으로 깨어 남의 쓰기와 끊김을 본다.
TICK = 1.0
RIVAL_WINDOW = 10.0


class Speaker:
    """HID++ 통로 하나. 열고, 묻고, 쓰고, 남의 대답을 센다."""

    def __init__(self, path):
        self.dev = hid.device()
        self.dev.open_path(path)
        self.led = None
        self.rivals = 0
        try:
            # 기능 번호는 펌웨어가 정한다(지금은 4). 박아 두지 않고 물어서 쓴다.
            self.led = self._ask(ROOT, GET_FEATURE, LED_EFFECTS >> 8, LED_EFFECTS & 0xFF)[4]
            if not self.led:
                raise IOError("조명 기능(0x8070)이 없는 장치")
        except Exception:
            self.dev.close()
            raise

    @staticmethod
    def find():
        for d in hid.enumerate(VENDOR, PRODUCT):
            if d["usage_page"] == USAGE_PAGE and d["usage"] == USAGE:
                return d["path"]
        return None

    def close(self):
        self.dev.close()

    def _ask(self, feature, fn, *params):
        head = bytes([LONG, DEVICE, feature, fn << 4 | SWID])
        packet = head + bytes(params) + bytes(REPORT - len(head) - len(params))
        why = "스피커에 쓰지 못함"
        for _ in range(TRIES):
            if self.dev.write(packet) < 0:
                time.sleep(WRITE_PAUSE)
                continue
            reply = self._reply(head)
            if reply is not None:
                return reply
            why = "스피커가 대답하지 않음"
        raise IOError(why)

    def _reply(self, head):
        """head 로 시작하는 대답. ACK_SECONDS 안에 안 오면 None."""
        deadline = time.monotonic() + ACK_SECONDS
        while True:
            left = deadline - time.monotonic()
            reply = bytes(self.dev.read(REPORT, max(1, int(left * 1000)))) if left > 0 else b""
            if not reply:
                return None
            if reply[:4] == head:
                return reply
            if reply[:3] == bytes([LONG, DEVICE, 0xFF]) and reply[3:5] == head[2:]:
                raise IOError(f"스피커가 명령을 거절함 (HID++ 오류 {reply[5]})")
            self._note(reply)

    def _note(self, reply):
        """내 것이 아닌 보고. 남이 조명을 쓴 것에 대한 대답이면 센다."""
        if (len(reply) >= 4 and reply[0] == LONG and reply[2] == self.led
                and reply[3] >> 4 == SET_EFFECT and reply[3] & 0xF not in (0, SWID)):
            self.rivals += 1

    def listen(self):
        """쌓인 보고를 비우고, 지난번 뒤로 남이 조명에 쓴 횟수를 돌려준다."""
        while True:
            reply = bytes(self.dev.read(REPORT, 1))
            if not reply:
                break
            self._note(reply)
        heard, self.rivals = self.rivals, 0
        return heard

    def set_zone(self, zone, rgb):
        self._ask(self.led, SET_EFFECT, zone, FIXED, *rgb, FIXED_TAIL)

    def get_zone(self, zone):
        """(효과 번호, (r, g, b)). 고정 효과가 아니면 색은 그 효과의 인자다."""
        reply = self._ask(self.led, GET_EFFECT, zone)
        return reply[5], tuple(reply[6:9])


def open_speaker():
    path = Speaker.find()
    return Speaker(path) if path else None


def hex_of(rgb):
    return "%02x%02x%02x" % tuple(rgb)


class Follower:
    """대시보드 쪽. show() 로 받은 구역 색을 자기 스레드에서 스피커에 맞춘다.

    조명 스레드 안에서 하지 않는 까닭: HID 목록을 훑는 데 160ms, 여는 데 60ms 가
    든다(2026-12-01 실측). 스피커가 안 붙어 있는 동안 팬 효과가 10초마다 멈칫하게 된다.
    """

    def __init__(self, opener=None, clock=time.monotonic):
        self.opener = opener or open_speaker
        self.clock = clock
        self.dev = None
        self.want = None        # 보낼 구역 색. None 이면 손을 뗀다
        self.sent = None        # 장치가 받았다고 대답한 구역 색
        self.checked = 0        # 되읽어 본 횟수. 다음에 볼 구역을 고른다
        self.next_try = 0.0
        self.error = ""
        self.rivals = deque()   # 남이 조명에 쓴 시각 (최근 RIVAL_WINDOW 초)
        self.wake = threading.Event()
        self.log = lambda msg: None

    def show(self, zones):
        """zones: 구역 넷의 (r, g, b), 또는 None(손을 뗀다). 기다리지 않는다."""
        zones = None if zones is None else [tuple(z) for z in zones]
        if zones != self.want:
            self.want = zones
            self.wake.set()

    def start(self, log=None):
        """log: 붙고 끊긴 것을 적을 함수. 색이 안 닿기 시작한 때를 나중에 알 수 있게."""
        if log is not None:
            self.log = log
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        while True:
            self.wake.wait(TICK)
            self.wake.clear()
            self.step()

    def step(self):
        """한 바퀴: 붙고 -> 남이 썼나 듣고 -> 장치의 색이 원하는 것과 다르면 보낸다."""
        if not self._connect():
            return
        want = self.want
        try:
            now = self.clock()
            heard = self.dev.listen()
            self.rivals.extend([now] * heard)
            while self.rivals and now - self.rivals[0] > RIVAL_WINDOW:
                self.rivals.popleft()
            # 남이 썼으면 우리가 보낸 색은 이미 덮였다. 손을 뗐으면 장치의 색은 우리 것이 아니다.
            if heard or want is None:
                self.sent = None
            elif self.sent is not None and not self._holds():
                self.sent = None
            if want is not None and want != self.sent:
                for zone, rgb in enumerate(want):
                    self.dev.set_zone(zone, rgb)
                self.sent = want
        except Exception as e:
            self._drop(str(e) or type(e).__name__)

    def _holds(self):
        """장치가 보낸 색을 아직 들고 있는가. 한 바퀴에 구역 하나씩 되읽는다.

        대답을 받았다고 끝이 아니다. 듣지 못한 사이에 덮였거나 스피커가 제 조명으로
        돌아가도 모르고 지나가면, 보낸 줄만 알고 몇 시간을 틀린 색으로 둔다.
        """
        zone = self.checked % ZONES
        self.checked += 1
        return self.dev.get_zone(zone) == (FIXED, self.sent[zone])

    def _connect(self):
        if self.dev is not None:
            return True
        now = self.clock()
        if now < self.next_try:
            return False
        self.next_try = now + RETRY_SECONDS
        try:
            dev = self.opener()
        except Exception as e:
            self.error = str(e) or type(e).__name__
            return False
        if dev is None:
            self.error = "스피커 없음"
            return False
        self.dev, self.sent, self.error = dev, None, ""
        self.log("스피커 붙음")
        return True

    def _drop(self, why):
        self.error = why
        self.log(f"스피커 끊김: {why}")
        try:
            self.dev.close()
        except Exception:
            pass
        self.dev, self.sent = None, None
        self.rivals.clear()
        self.next_try = self.clock() + RETRY_SECONDS

    def snapshot(self):
        """rivals 는 최근 RIVAL_WINDOW 초에 남이 조명에 쓴 횟수, sent 는 장치가 받았다고
        대답한 색(구역이 서로 다르면 평균).

        남이 쓰는 동안에는 sent 를 비운다. 덮일 때마다 다시 보내기는 하지만, 계속 쓰는
        상대라면 보낸 직후 또 덮여서 지금 스피커가 그 색이라고 말할 수 없다.
        """
        sent, rivals = self.sent, len(self.rivals)
        if sent is not None and not rivals:
            mean = hex_of([sum(z[i] for z in sent) // len(sent) for i in range(3)])
        else:
            mean = None
        return {"present": self.dev is not None, "error": self.error, "sent": mean, "rivals": rivals}


def main():
    sp = open_speaker()
    if sp is None:
        print("G560 을 못 찾았다")
        return 1
    try:
        if len(sys.argv) > 1:
            text = sys.argv[1].lstrip("#")
            rgb = tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
            for zone in range(ZONES):
                sp.set_zone(zone, rgb)
        for zone, name in enumerate(ZONE_NAMES):
            effect, rgb = sp.get_zone(zone)
            print(f"{name:6s} 효과 {effect}  #{hex_of(rgb)}")
        sp.listen()
        time.sleep(3.0)
        print(f"3초 동안 남이 조명에 쓴 횟수: {sp.listen()}")
    finally:
        sp.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
