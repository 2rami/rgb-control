"""키보드가 색을 따라가고 꺼지는 것, 크라켄 화면을 재우고 깨우는 것. 장치 없이 돈다."""

import unittest
from unittest.mock import patch

import keychron
import kraken as kr


class FakeKeyboard:
    def __init__(self, brightness=200, fail=False):
        self.brightness = brightness
        self.fail = fail
        self.calls = []

    def read(self):
        return {"brightness": self.brightness, "hue": 0, "sat": 0}

    def set_color(self, hue, sat):
        if self.fail:
            raise IOError("빠짐")
        self.calls.append(("color", hue, sat))

    def set_brightness(self, value):
        if self.fail:
            raise IOError("빠짐")
        self.calls.append(("brightness", value))

    def close(self):
        pass


class KeyboardTests(unittest.TestCase):
    def test_follows_color_and_goes_dark(self):
        kb = FakeKeyboard(brightness=200)
        f = keychron.Follower(opener=lambda: kb)
        f.show((255, 136, 0))
        hue, sat, _ = keychron.hsv_of((255, 136, 0))
        self.assertEqual(kb.calls, [("color", hue, sat), ("brightness", 200)])
        kb.calls.clear()
        f.show((255, 136, 0))
        self.assertEqual(kb.calls, [], "the same color again sends nothing")
        f.show((0, 0, 0))
        self.assertEqual(kb.calls, [("brightness", 0)], "black is brightness 0, its hue kept")
        kb.calls.clear()
        f.show((255, 136, 0))
        self.assertEqual(kb.calls, [("color", hue, sat), ("brightness", 200)], "and the color comes back at the keyboard's own brightness")

    def test_dimmer_color_dims_the_keyboard(self):
        kb = FakeKeyboard(brightness=200)
        f = keychron.Follower(opener=lambda: kb)
        f.show((128, 0, 0))
        self.assertEqual(kb.calls[-1], ("brightness", round(200 * 128 / 255)))

    def test_a_dark_keyboard_from_last_run_comes_back_full(self):
        kb = FakeKeyboard(brightness=0)
        f = keychron.Follower(opener=lambda: kb)
        f.show((255, 255, 255))
        self.assertEqual(kb.calls[-1], ("brightness", 255))

    def test_unplugged_is_retried_later_not_every_frame(self):
        now = [0.0]
        opened = []
        broken = FakeKeyboard(fail=True)

        def opener():
            opened.append(now[0])
            return broken

        f = keychron.Follower(opener=opener, clock=lambda: now[0])
        f.show((255, 0, 0))
        self.assertFalse(f.snapshot()["ok"])
        f.show((255, 0, 0))
        self.assertEqual(len(opened), 1, "no second try within the wait")
        now[0] += keychron.RETRY_SECONDS
        broken.fail = False
        f.show((255, 0, 0))
        self.assertEqual(len(opened), 2)
        self.assertTrue(f.snapshot()["ok"])

    def test_no_keyboard(self):
        f = keychron.Follower(opener=lambda: None)
        f.show((255, 0, 0))
        self.assertEqual(f.snapshot(), {"ok": False, "error": "키보드 없음", "sent": None})


class KrakenScreenTests(unittest.TestCase):
    def make(self, brightness):
        k = kr.Kraken()
        k.dev = type("Dev", (), {"bulk_device": object()})()
        writes = []
        patches = [
            patch.object(kr.L, "read_screen", return_value=(1, brightness)),
            patch.object(kr.L, "Stream", return_value=object()),
            patch.object(kr.L, "write_screen", side_effect=lambda dev, b, o: writes.append((b, o))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        k.screen_ready()
        return k, writes

    def test_sleep_darkens_once_and_wake_restores(self):
        k, writes = self.make(brightness=70)
        k.sleep_screen(False)
        self.assertEqual(writes, [], "awake already: nothing sent")
        k.sleep_screen(True)
        k.sleep_screen(True)
        self.assertEqual(writes, [(0, 1)], "dark once, in its own orientation")
        k.sleep_screen(False)
        self.assertEqual(writes, [(0, 1), (70, 1)], "woken at the brightness read")

    def test_a_screen_left_dark_wakes_at_full(self):
        k, writes = self.make(brightness=0)
        self.assertTrue(k.dimmed)
        k.sleep_screen(False)
        self.assertEqual(writes, [(100, 1)])


if __name__ == "__main__":
    unittest.main()
