"""키크론 키보드(Q3 HE 8K) 조명. 팬 색을 따라가고 모니터가 꺼지면 같이 꺼진다.

키보드는 OpenRGB 에 안 잡힌다. QMK 펌웨어의 VIA 통로(raw HID, 사용 페이지
0xFF60)로 RGB 매트릭스의 색(색상·채도)과 밝기만 바꾼다. 효과(숨쉬기 등)는
사람이 키크론 런처로 고른 그대로 둔다 - 고른 효과를 우리 색으로 돌린다.

저장 명령(id_custom_save)은 보내지 않는다. VIA 의 값 바꾸기는 EEPROM 을
안 건드려서, 대시보드가 없을 때 키보드를 다시 꽂으면 런처로 저장한 색으로
돌아간다. EEPROM 을 초당 쓰면 닳기도 한다.

  python keychron.py            지금 값 읽기
  python keychron.py ff8800     그 색으로 (저장 안 함)
"""

import colorsys
import sys
import time

import hid

VENDOR = 0x3434
RAW_USAGE_PAGE = 0xFF60
REPORT = 32

# VIA 명령: 값 바꾸기·읽기, 채널 3 = QMK RGB 매트릭스, 값 1 밝기·4 색(색상, 채도)
SET_VALUE, GET_VALUE = 0x07, 0x08
RGB_MATRIX = 0x03
BRIGHTNESS, COLOR = 0x01, 0x04

# 못 찾거나 끊긴 뒤 다시 찾는 간격. 찾을 때마다 HID 목록을 훑는다.
RETRY_SECONDS = 10.0


class Keyboard:
    """VIA 통로 하나. 열고, 묻고, 바꾼다."""

    def __init__(self, path):
        self.dev = hid.device()
        self.dev.open_path(path)

    @staticmethod
    def find():
        for d in hid.enumerate(VENDOR, 0):
            if d["usage_page"] == RAW_USAGE_PAGE:
                return d["path"]
        return None

    def close(self):
        self.dev.close()

    def _ask(self, *data):
        self.dev.write(bytes([0]) + bytes(data) + bytes(REPORT - len(data)))
        # 키보드는 받은 것을 고쳐 되돌려 준다. 읽어서 비워 두지 않으면 다음 대답과 섞인다.
        reply = self.dev.read(REPORT, 200)
        if len(reply) < len(data) or list(reply[:3]) != list(data[:3]):
            raise IOError(f"VIA 대답이 다름: {bytes(reply[:6]).hex(' ')}")
        return reply

    def read(self):
        b = self._ask(GET_VALUE, RGB_MATRIX, BRIGHTNESS)[3]
        hue, sat = self._ask(GET_VALUE, RGB_MATRIX, COLOR)[3:5]
        return {"brightness": b, "hue": hue, "sat": sat}

    def set_brightness(self, value):
        self._ask(SET_VALUE, RGB_MATRIX, BRIGHTNESS, int(value))

    def set_color(self, hue, sat):
        self._ask(SET_VALUE, RGB_MATRIX, COLOR, int(hue), int(sat))


def open_keyboard():
    path = Keyboard.find()
    return Keyboard(path) if path else None


def hsv_of(rgb):
    """(r, g, b) 0~255 를 VIA 의 (색상, 채도, 밝기 비율) 로. 색상·채도는 0~255."""
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    return round(h * 255) % 256, round(s * 255), v


class Follower:
    """대시보드 쪽. show() 에 지금 색을 주면 바뀐 것만 키보드에 보낸다.

    밝기는 키보드에 원래 맞춰 둔 값에 색의 밝기를 곱한다. 그래서 검정(조명
    끄기·모니터 꺼짐)이면 0 이 되고, 다시 색이 오면 원래 밝기로 돌아온다.
    """

    def __init__(self, opener=None, clock=time.monotonic):
        self.opener = opener or open_keyboard
        self.clock = clock
        self.kb = None
        self.full = 255
        self.sent = None
        self.next_try = 0.0
        self.error = ""

    def _connect(self):
        if self.kb is not None:
            return True
        now = self.clock()
        if now < self.next_try:
            return False
        self.next_try = now + RETRY_SECONDS
        try:
            kb = self.opener()
            if kb is None:
                self.error = "키보드 없음"
                return False
            got = kb.read()
        except Exception as e:
            self.error = str(e) or type(e).__name__
            return False
        self.kb = kb
        # 0 은 꺼진 채로 끝난 지난 실행이 남긴 값이다. 그 0 을 원래 밝기로 삼으면 영영 어둡다.
        self.full = got["brightness"] or 255
        self.sent = None
        self.error = ""
        return True

    def show(self, rgb):
        """rgb: (r, g, b). 보낼 것이 없거나 키보드가 없으면 조용히 넘어간다."""
        if not self._connect():
            return
        hue, sat, v = hsv_of(rgb)
        want = (hue, sat, round(self.full * v))
        if want == self.sent:
            return
        try:
            if want[2] and (self.sent is None or want[:2] != self.sent[:2]):
                self.kb.set_color(hue, sat)
            if self.sent is None or want[2] != self.sent[2]:
                self.kb.set_brightness(want[2])
        except Exception as e:
            self.error = str(e) or type(e).__name__
            try:
                self.kb.close()
            except Exception:
                pass
            self.kb = None
            return
        self.sent = want

    def snapshot(self):
        return {"ok": self.kb is not None, "error": self.error,
                "sent": None if self.sent is None else dict(zip(("hue", "sat", "brightness"), self.sent))}


def main():
    kb = open_keyboard()
    if kb is None:
        print("키크론 VIA 통로를 못 찾았다")
        return 1
    try:
        if len(sys.argv) > 1:
            hexcolor = sys.argv[1].lstrip("#")
            rgb = tuple(int(hexcolor[i:i + 2], 16) for i in (0, 2, 4))
            f = Follower(opener=lambda: kb)
            f.show(rgb)
        print(kb.read())
    finally:
        kb.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
