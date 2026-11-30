"""방 조명(Hue). 브리지 없이 돈다 - 실제 조명은 건드리지 않는다."""

import json
import ssl
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flask import Flask

import hue

LIVING = "11111111-1111-4111-8111-111111111111"
STUDY = "22222222-2222-4222-8222-222222222222"
DESK_ZONE = "33333333-3333-4333-8333-333333333333"


def raw_light(lid, device, name, on=True, bri=50.0, xy=(0.5, 0.4), mirek=None, color=True, ct=True):
    out = {"id": lid, "owner": {"rid": device, "rtype": "device"}, "metadata": {"name": name},
           "on": {"on": on}, "dimming": {"brightness": bri}}
    if ct:
        out["color_temperature"] = {"mirek": mirek, "mirek_valid": mirek is not None,
                                    "mirek_schema": {"mirek_minimum": 153, "mirek_maximum": 454}}
    if color:
        out["color"] = {"xy": {"x": xy[0], "y": xy[1]}}
    return out


def raw_home():
    return {
        "light": [
            raw_light("L1", "D1", "스탠드", xy=hue.xy_of((255, 0, 0))),
            raw_light("L2", "D2", "천장", on=False, xy=hue.xy_of((0, 0, 255))),
            raw_light("L3", "D3", "책상", color=False, mirek=370),
            raw_light("L4", "D4", "멀티탭", color=False, ct=False),
        ],
        "grouped_light": [
            {"id": "G1", "on": {"on": True}, "dimming": {"brightness": 61.7}},
            {"id": "G2", "on": {"on": True}, "dimming": {"brightness": 30.0}},
            {"id": "G3", "on": {"on": False}, "dimming": {"brightness": 0.0}},
        ],
        "room": [
            {"id": STUDY, "metadata": {"name": "서재"},
             "children": [{"rid": "D3", "rtype": "device"}, {"rid": "D4", "rtype": "device"}],
             "services": [{"rid": "G2", "rtype": "grouped_light"}]},
            {"id": LIVING, "metadata": {"name": "거실"},
             "children": [{"rid": "D1", "rtype": "device"}, {"rid": "D2", "rtype": "device"}],
             "services": [{"rid": "G1", "rtype": "grouped_light"}]},
            {"id": "no-group", "metadata": {"name": "빈 방"}, "children": [], "services": []},
        ],
        "zone": [
            {"id": DESK_ZONE, "metadata": {"name": "책상 둘레"}, "children": [{"rid": "L2", "rtype": "light"}],
             "services": [{"rid": "G3", "rtype": "grouped_light"}]},
        ],
        "scene": [
            {"id": "S2", "metadata": {"name": "휴식"}, "group": {"rid": LIVING, "rtype": "room"},
             "status": {"active": "static"}},
            {"id": "S1", "metadata": {"name": "집중"}, "group": {"rid": LIVING, "rtype": "room"},
             "status": {"active": "inactive"}},
            {"id": "S3", "metadata": {"name": "독서"}, "group": {"rid": STUDY, "rtype": "room"}},
        ],
    }


class FakeBridge:
    def __init__(self, rooms=None):
        self.rooms = hue.rooms_of(raw_home()) if rooms is None else rooms
        self.calls = []
        self.reads = []
        self.fail = None
        self.closed = False

    def read(self, kinds=hue.KINDS):
        if self.fail:
            raise self.fail
        self.reads.append(kinds)
        return [dict(r) for r in self.rooms]

    def set(self, kind, rid, change, seconds=None):
        if self.fail:
            raise self.fail
        self.calls.append((kind, rid, change, seconds))

    def recall(self, scene):
        self.calls.append(("scene", scene))

    def close(self):
        self.closed = True


class ColorTests(unittest.TestCase):
    def test_known_points(self):
        for rgb, want in (((255, 0, 0), (0.64, 0.33)), ((255, 255, 255), (0.3127, 0.329))):
            x, y = hue.xy_of(rgb)
            self.assertAlmostEqual(x, want[0], places=3)
            self.assertAlmostEqual(y, want[1], places=3)
        self.assertIsNone(hue.xy_of((0, 0, 0)), "black has no color to send")

    def test_round_trip_keeps_the_hue(self):
        for rgb in ((255, 136, 0), (155, 215, 255), (0, 255, 64)):
            back = hue.rgb_of(hue.xy_of(rgb))
            for a, b in zip(rgb, back):
                self.assertLessEqual(abs(a - b), 2, f"{rgb} came back as {back}")

    def test_change_keeps_only_known_names_and_ranges(self):
        self.assertEqual(hue.clean_change({"on": "yes", "brightness": 400, "color": "zzzzzz",
                                           "kelvin": 100, "alert": "breathe"}),
                         {"brightness": 100, "kelvin": 2000})
        self.assertEqual(hue.clean_change({"brightness": True, "kelvin": float("nan")}), {},
                         "true is not brightness 1")
        self.assertEqual(hue.clean_change({"color": "#FF0000", "kelvin": 2700}),
                         {"xy": hue.xy_of((255, 0, 0))}, "color wins over color temperature")
        self.assertEqual(hue.clean_change({"color": "000000"}), {})

    def test_body(self):
        body = hue.body_of({"on": True, "brightness": 40, "xy": (0.5, 0.4)}, seconds=1.5)
        self.assertEqual(body, {"on": {"on": True}, "dimming": {"brightness": 40},
                                "color": {"xy": {"x": 0.5, "y": 0.4}}, "dynamics": {"duration": 1500}})
        self.assertEqual(hue.body_of({"kelvin": 2700}), {"color_temperature": {"mirek": 370}})


class SaveTests(unittest.TestCase):
    def test_unknown_names_and_shapes_are_dropped(self):
        raw = {"host": "192.168.0.3", "id": "ECB5", "key": "short", "follow": [LIVING, "x", 3],
               "debug": True}
        self.assertEqual(hue._clean(raw), {"host": "192.168.0.3", "follow": [LIVING]})
        self.assertEqual(hue._clean(["not", "a", "dict"]), {})

    def test_saving_one_thing_keeps_the_rest(self):
        with TemporaryDirectory() as tmp, patch.object(hue, "SAVE", Path(tmp) / "hue.json"):
            self.assertEqual(hue.load(), {}, "no file yet")
            hue.save(host="192.168.0.3", id="ecb5fafffe000000", key="k" * 40)
            hue.save(follow=[LIVING])
            self.assertEqual(hue.load(), {"host": "192.168.0.3", "id": "ecb5fafffe000000",
                                          "key": "k" * 40, "follow": [LIVING]})
            hue.SAVE.write_text("{broken", encoding="utf-8")
            self.assertEqual(hue.load(), {})
            with self.assertRaises(hue.NotPaired):
                hue.open_bridge()


class TlsTests(unittest.TestCase):
    def test_verification_stays_on_and_trusts_only_the_hue_root(self):
        ctx = hue._context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        names = [dict(part[0] for part in ca["subject"])["commonName"] for ca in ctx.get_ca_certs()]
        self.assertEqual(names, ["root-bridge"])


class RoomsOfTests(unittest.TestCase):
    def setUp(self):
        self.rooms = {r["name"]: r for r in hue.rooms_of(raw_home())}

    def test_rooms_then_zones_by_name(self):
        self.assertEqual(list(self.rooms), ["거실", "서재", "책상 둘레"], "no group, no row")
        self.assertEqual([self.rooms[n]["kind"] for n in self.rooms], ["room", "room", "zone"])

    def test_a_room_owns_devices_and_a_zone_owns_lights(self):
        self.assertEqual([l["name"] for l in self.rooms["거실"]["lights"]], ["스탠드", "천장"])
        self.assertEqual([l["name"] for l in self.rooms["책상 둘레"]["lights"]], ["천장"])

    def test_state_comes_from_the_group_and_color_from_lit_lights(self):
        living = self.rooms["거실"]
        self.assertEqual((living["group"], living["on"], living["brightness"]), ("G1", True, 62))
        self.assertEqual(living["color"], "ff0000", "the light that is off does not tint the room")
        self.assertIsNone(living["kelvin"])
        self.assertEqual(self.rooms["책상 둘레"]["color"], "0000ff", "all off: the color they had")

    def test_what_a_room_can_do(self):
        study = self.rooms["서재"]
        self.assertFalse(study["can_color"])
        self.assertIsNone(study["color"])
        self.assertEqual(study["kelvin"], 2703, "the plug has no color temperature to disagree with")
        self.assertEqual(study["kelvin_range"], [2203, 6536])
        self.assertTrue(self.rooms["거실"]["can_color"])

    def test_scenes_belong_to_their_room(self):
        self.assertEqual(self.rooms["거실"]["scenes"], [{"id": "S1", "name": "집중", "active": False},
                                                        {"id": "S2", "name": "휴식", "active": True}])
        self.assertEqual(self.rooms["서재"]["scenes"], [{"id": "S3", "name": "독서", "active": False}])


class RoomsTests(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.bridge = FakeBridge()
        self.opened = []
        self.saved = []

        def opener():
            self.opened.append(self.now[0])
            return self.bridge

        self.rooms = hue.Rooms(opener=opener, clock=lambda: self.now[0], follow=[],
                               remember=self.saved.append)
        self.rooms.step()

    def later(self, seconds):
        self.now[0] += seconds
        self.rooms.step()

    def room(self, rid):
        return next(r for r in self.rooms.snapshot()["rooms"] if r["id"] == rid)

    def test_connects_and_lists(self):
        snap = self.rooms.snapshot()
        self.assertTrue(snap["ok"])
        self.assertEqual([(r["name"], r["follow"]) for r in snap["rooms"]],
                         [("거실", False), ("서재", False), ("책상 둘레", False)])

    def test_polls_read_only_what_moves(self):
        self.later(hue.POLL_SECONDS)
        self.assertEqual(self.bridge.reads, [hue.KINDS, hue.LIVE])
        self.rooms.command({"room": LIVING, "on": False})
        self.later(1)
        self.assertEqual(self.bridge.reads[-1], hue.KINDS, "a command changes which scene is active")
        self.later(hue.SHAPE_SECONDS)
        self.assertEqual(self.bridge.reads[-1], hue.KINDS, "and now and then, for new rooms and scenes")

    def test_only_known_rooms_and_shapes(self):
        for bad in (None, "x", {}, {"room": "nope", "on": True}, {"room": ["x"], "on": True},
                    {"room": LIVING}, {"room": LIVING, "on": "yes"},
                    {"room": LIVING, "scene": "S3"}, {"room": LIVING, "scene": {"id": "S1"}},
                    {"room": STUDY, "color": "ff0000"}):
            ok, why = self.rooms.command(bad)
            self.assertFalse(ok, bad)
            self.assertTrue(why)
        self.later(1)
        self.assertEqual(self.bridge.calls, [])

    def test_a_dragged_slider_sends_only_its_last_value(self):
        for value in (20, 55, 80):
            self.assertEqual(self.rooms.command({"room": LIVING, "brightness": value}), (True, ""))
        self.assertEqual(self.room(LIVING)["brightness"], 80, "shown before it is sent")
        self.later(0.1)
        self.assertEqual(self.bridge.calls, [("grouped_light", "G1", {"on": True, "brightness": 80}, None)])
        self.assertEqual(self.rooms.pending, {})

    def test_one_command_a_second(self):
        self.rooms.command({"room": LIVING, "on": False})
        self.rooms.command({"room": STUDY, "kelvin": 1000})
        self.later(0.1)
        self.assertEqual(len(self.bridge.calls), 1)
        self.later(0.5)
        self.assertEqual(len(self.bridge.calls), 1, "the second waits its turn")
        self.later(0.5)
        self.assertEqual(self.bridge.calls[1], ("grouped_light", "G2", {"on": True, "kelvin": 2203}, None),
                         "clamped to what the room's lights can do")

    def test_a_scene_replaces_what_was_waiting(self):
        self.rooms.command({"room": LIVING, "brightness": 10})
        self.rooms.command({"room": LIVING, "scene": "S1"})
        self.rooms.command({"room": LIVING, "brightness": 90})
        self.later(0.1)
        self.assertEqual(self.bridge.calls, [("scene", "S1")])
        self.later(1)
        self.assertEqual(self.bridge.calls[1:], [("grouped_light", "G1", {"on": True, "brightness": 90}, None)])

    def test_following_is_off_until_asked(self):
        self.rooms.show((255, 0, 0))
        self.later(1)
        self.assertEqual(self.bridge.calls, [])

    def test_follows_only_changes_and_slowly(self):
        self.assertEqual(self.rooms.command({"room": LIVING, "follow": True}), (True, ""))
        self.assertEqual(self.saved, [[LIVING]])
        red, blue = hue.xy_of((255, 0, 0)), hue.xy_of((0, 0, 255))
        self.rooms.show((255, 0, 0))
        self.later(0.1)
        self.assertEqual(self.bridge.calls, [("grouped_light", "G1", {"xy": red}, 1.0)],
                         "color only, with a transition as long as the wait")
        self.assertEqual(self.room(LIVING)["color"], "ff0000")
        self.later(1)
        self.assertEqual(len(self.bridge.calls), 1, "same color: nothing sent")
        self.rooms.show((0, 255, 0))
        self.later(0.1)
        self.assertEqual(len(self.bridge.calls), 2)
        self.rooms.show((0, 0, 255))
        self.later(0.5)
        self.assertEqual(len(self.bridge.calls), 2, "not more than once a second")
        self.rooms.show((0, 0, 0))
        self.later(0.5)
        self.assertEqual(self.bridge.calls[2], ("grouped_light", "G1", {"xy": blue}, 1.0),
                         "black (PC lights off or monitor dark) holds the last color")

    def test_does_not_follow_into_a_room_that_is_off(self):
        self.rooms.command({"room": DESK_ZONE, "follow": True})
        self.rooms.show((255, 0, 0))
        self.later(1)
        self.assertEqual(self.bridge.calls, [])

    def test_rooms_take_turns(self):
        self.bridge.rooms = [dict(r, on=True, can_color=True) for r in self.bridge.rooms]
        self.later(hue.POLL_SECONDS)
        for rid in (LIVING, DESK_ZONE):
            self.rooms.command({"room": rid, "follow": True})
        self.rooms.show((255, 0, 0))
        self.later(1)
        self.later(1)
        self.assertEqual([(c[1], c[3]) for c in self.bridge.calls], [("G1", 2.0), ("G3", 1.0)])

    def test_a_color_picked_by_hand_stops_following(self):
        self.rooms.command({"room": LIVING, "follow": True})
        self.rooms.command({"room": LIVING, "color": "00ff00"})
        self.assertEqual(self.saved, [[LIVING], []])
        self.assertFalse(self.room(LIVING)["follow"])
        self.rooms.command({"room": LIVING, "follow": True})
        self.rooms.command({"room": LIVING, "brightness": 30})
        self.assertTrue(self.room(LIVING)["follow"], "brightness is not the follower's business")

    def test_a_room_without_color_cannot_follow(self):
        ok, why = self.rooms.command({"room": STUDY, "follow": True})
        self.assertFalse(ok)
        self.assertEqual(self.saved, [])

    def test_lost_bridge_is_retried_later_and_old_commands_are_dropped(self):
        self.rooms.command({"room": LIVING, "on": False})
        self.bridge.fail = OSError("timed out")
        self.later(0.1)
        snap = self.rooms.snapshot()
        self.assertEqual((snap["ok"], snap["error"]), (False, "timed out"))
        self.assertTrue(self.bridge.closed)
        self.assertEqual(self.rooms.pending, {})
        self.assertEqual(self.rooms.command({"room": LIVING, "on": True}), (False, "timed out"))
        self.bridge.fail = None
        self.later(1)
        self.assertEqual(len(self.opened), 1, "no second try within the wait")
        self.later(hue.RETRY_SECONDS)
        self.assertEqual(len(self.opened), 2)
        self.assertTrue(self.rooms.snapshot()["ok"])
        self.assertEqual(self.bridge.calls, [])

    def test_a_refusal_keeps_the_connection(self):
        self.rooms.command({"room": LIVING, "on": False})
        self.bridge.fail = hue.HueError(503, "busy")
        with patch.object(self.bridge, "read", return_value=self.bridge.rooms):
            self.later(0.1)
        snap = self.rooms.snapshot()
        self.assertTrue(snap["ok"])
        self.assertIn("busy", snap["error"])
        self.assertEqual(self.rooms.pending, {}, "not sent again and again")

    def test_a_dead_key_is_a_lost_bridge(self):
        self.rooms.command({"room": LIVING, "on": False})
        self.bridge.fail = hue.HueError(403, "unauthorized")
        self.later(0.1)
        self.assertFalse(self.rooms.snapshot()["ok"])

    def test_no_key_yet(self):
        def opener():
            raise hue.NotPaired("키 없음")

        rooms = hue.Rooms(opener=opener, clock=lambda: 0.0, follow=[], remember=self.saved.append)
        rooms.step()
        self.assertEqual(rooms.snapshot(), {"ok": False, "error": "키 없음", "rooms": []})


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.bridge = FakeBridge()
        self.rooms = hue.Rooms(opener=lambda: self.bridge, clock=lambda: 0.0, follow=[],
                               remember=lambda ids: None)
        self.rooms.step()
        app = Flask(__name__)
        app.register_blueprint(hue.routes(self.rooms))
        self.client = app.test_client()

    def test_a_command_comes_back_with_the_state(self):
        got = self.client.post("/api/hue", json={"room": LIVING, "brightness": 33}).get_json()
        self.assertEqual((got["ok"], got["message"]), (True, ""))
        living = next(r for r in got["hue"]["rooms"] if r["id"] == LIVING)
        self.assertEqual((living["on"], living["brightness"]), (True, 33))
        self.rooms.step()
        self.assertEqual(self.bridge.calls, [("grouped_light", "G1", {"on": True, "brightness": 33}, None)])

    def test_garbage_is_refused_not_raised(self):
        for body in (b"not json", b"[1, 2]", json.dumps({"room": 7}).encode()):
            reply = self.client.post("/api/hue", data=body)
            self.assertEqual(reply.status_code, 200)
            self.assertFalse(reply.get_json()["ok"])
        self.rooms.step()
        self.assertEqual(self.bridge.calls, [])


if __name__ == "__main__":
    unittest.main()
