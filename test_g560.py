"""스피커 조명: HID++ 바이트, 남의 쓰기 세기, 끊겼다 다시 붙기. 장치 없이 돈다."""

import unittest
from unittest.mock import patch

import g560

LED = 4
ACK = bytes(16)


def head(feature, fn, swid=g560.SWID):
    return bytes([0x11, 0xFF, feature, fn << 4 | swid])


class FakeHid:
    """쓴 것을 적고, 정해 둔 대답을 돌려준다."""

    def __init__(self):
        self.written = []
        self.inbox = []
        self.silent = 0         # 앞으로 이만큼은 대답하지 않는다
        self.write_fails = 0    # 앞으로 이만큼은 쓰기가 실패한다
        self.before_ack = []    # 내 대답보다 먼저 도착할 남의 보고
        self.closed = False

    def open_path(self, path):
        pass

    def close(self):
        self.closed = True

    def write(self, data):
        if self.write_fails:
            self.write_fails -= 1
            return -1
        data = bytes(data)
        self.written.append(data)
        if self.silent:
            self.silent -= 1
            return len(data)
        self.inbox += self.before_ack
        self.before_ack = []
        if data[2] == g560.ROOT:
            self.inbox.append(data[:4] + bytes([LED]) + bytes(15))
        elif data[3] >> 4 == g560.GET_EFFECT:
            self.inbox.append(data[:5] + bytes([g560.FIXED, 0x12, 0x34, 0x56, 0x02]) + bytes(10))
        else:
            self.inbox.append(data[:4] + ACK)
        return len(data)

    def read(self, size, timeout_ms=0):
        return list(self.inbox.pop(0)) if self.inbox else []


def open_fake():
    fake = FakeHid()
    with patch.object(g560.hid, "device", return_value=fake):
        return g560.Speaker(b"path"), fake


class SpeakerTests(unittest.TestCase):
    def test_asks_feature_index_then_sets_zone(self):
        sp, fake = open_fake()
        self.assertEqual(fake.written[0], head(g560.ROOT, g560.GET_FEATURE) + bytes([0x80, 0x70]) + bytes(14))
        sp.set_zone(2, (255, 136, 0))
        self.assertEqual(fake.written[1],
                         head(LED, g560.SET_EFFECT) + bytes([2, g560.FIXED, 255, 136, 0, 0x02]) + bytes(10))
        self.assertEqual(sp.get_zone(1), (g560.FIXED, (0x12, 0x34, 0x56)))

    def test_counts_only_other_writers_of_lighting(self):
        sp, fake = open_fake()
        fake.before_ack = [
            head(LED, g560.SET_EFFECT, swid=0xD) + ACK,   # G HUB 가 조명을 씀
            head(LED, g560.GET_EFFECT, swid=0xD) + ACK,   # 읽기만 한 것
            head(5, g560.SET_EFFECT, swid=0xD) + ACK,     # 다른 기능
            head(LED, g560.SET_EFFECT, swid=0) + ACK,     # 장치가 스스로 올린 알림
        ]
        sp.set_zone(0, (1, 2, 3))
        fake.inbox.append(head(LED, g560.SET_EFFECT, swid=0xA) + ACK)
        self.assertEqual(sp.listen(), 2)
        self.assertEqual(sp.listen(), 0)

    def test_resends_after_collision_and_gives_up_when_silent(self):
        sp, fake = open_fake()
        fake.write_fails, fake.silent = 1, 1
        with patch.object(g560, "ACK_SECONDS", 0.001), patch.object(g560.time, "sleep"):
            sp.set_zone(0, (9, 9, 9))
            self.assertEqual(len(fake.written), 3)   # 기능 묻기 + 대답 없던 것 + 다시 보낸 것
            fake.silent = g560.TRIES
            with self.assertRaisesRegex(IOError, "대답하지 않음"):
                sp.set_zone(0, (9, 9, 9))

    def test_refusal_is_an_error(self):
        sp, fake = open_fake()
        fake.silent = 1
        fake.inbox.append(bytes([0x11, 0xFF, 0xFF, LED, g560.SET_EFFECT << 4 | g560.SWID, 2]) + bytes(14))
        with self.assertRaisesRegex(IOError, "거절"):
            sp.set_zone(7, (0, 0, 0))

    def test_device_without_led_feature_is_closed(self):
        fake = FakeHid()
        fake.silent = 1
        fake.inbox.append(head(g560.ROOT, g560.GET_FEATURE) + bytes(16))
        with patch.object(g560.hid, "device", return_value=fake), self.assertRaises(IOError):
            g560.Speaker(b"path")
        self.assertTrue(fake.closed)


class FakeSpeaker:
    def __init__(self):
        self.zones = {}
        self.writes = 0
        self.heard = 0
        self.fail = False
        self.closed = False

    def listen(self):
        if self.fail:
            raise IOError("read error")
        heard, self.heard = self.heard, 0
        return heard

    def set_zone(self, zone, rgb):
        self.zones[zone] = rgb
        self.writes += 1

    def get_zone(self, zone):
        return g560.FIXED, self.zones[zone]

    def close(self):
        self.closed = True


RED, BLUE = (255, 0, 0), (0, 0, 255)


class FollowerTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.sp = FakeSpeaker()
        self.opened = 0

        def opener():
            self.opened += 1
            return self.sp

        self.f = g560.Follower(opener=opener, clock=lambda: self.now)

    def test_sends_changes_only_and_reports_what_was_acknowledged(self):
        self.f.show([RED] * 4)
        self.assertTrue(self.f.wake.is_set())
        self.f.step()
        self.assertEqual(self.sp.zones, {0: RED, 1: RED, 2: RED, 3: RED})
        self.assertEqual(self.f.snapshot(), {"present": True, "error": "", "sent": "ff0000", "rivals": 0})
        self.f.wake.clear()
        self.f.show([RED] * 4)
        self.assertFalse(self.f.wake.is_set())
        self.f.step()
        self.assertEqual(self.sp.writes, 4)
        self.f.show([RED, BLUE, RED, BLUE])
        self.f.step()
        self.assertEqual(self.sp.zones[1], BLUE)
        self.assertEqual(self.f.snapshot()["sent"], "7f007f")

    def test_takes_color_back_after_someone_else_writes(self):
        self.f.show([RED] * 4)
        self.f.step()
        self.sp.heard = 3
        self.now = 1.0
        self.f.step()
        self.assertEqual(self.sp.writes, 8)
        self.assertEqual(self.f.snapshot(), {"present": True, "error": "", "sent": None, "rivals": 3})
        self.now = 1.0 + g560.RIVAL_WINDOW + 0.1
        self.f.step()
        self.assertEqual(self.sp.writes, 8)
        self.assertEqual(self.f.snapshot(), {"present": True, "error": "", "sent": "ff0000", "rivals": 0})

    def test_notices_color_changed_without_a_sound(self):
        self.f.show([RED] * 4)
        self.f.step()
        self.sp.zones[2] = BLUE
        for _ in range(g560.ZONES):
            self.f.step()
        self.assertEqual(self.sp.zones[2], RED)
        self.assertEqual(self.sp.writes, 8)
        self.assertEqual(self.f.snapshot()["rivals"], 0)

    def test_hands_off_when_told_none(self):
        self.f.show([RED] * 4)
        self.f.step()
        self.f.show(None)
        self.f.step()
        self.assertEqual(self.sp.writes, 4)
        self.assertEqual(self.f.snapshot(), {"present": True, "error": "", "sent": None, "rivals": 0})

    def test_reopens_after_speaker_comes_back(self):
        logged = []
        self.f.log = logged.append
        self.f.show([RED] * 4)
        self.f.step()
        old, self.sp = self.sp, FakeSpeaker()
        old.fail = True
        self.f.step()
        self.assertTrue(old.closed)
        self.assertEqual(self.f.snapshot(), {"present": False, "error": "read error", "sent": None, "rivals": 0})
        self.f.step()
        self.assertEqual(self.opened, 1)
        self.now = g560.RETRY_SECONDS
        self.f.step()
        self.assertEqual(self.sp.zones, {0: RED, 1: RED, 2: RED, 3: RED})
        self.assertEqual(logged, ["스피커 붙음", "스피커 끊김: read error", "스피커 붙음"])

    def test_missing_speaker_is_not_present(self):
        f = g560.Follower(opener=lambda: None, clock=lambda: 0.0)
        f.show([RED] * 4)
        f.step()
        self.assertEqual(f.snapshot(), {"present": False, "error": "스피커 없음", "sent": None, "rivals": 0})


if __name__ == "__main__":
    unittest.main()
