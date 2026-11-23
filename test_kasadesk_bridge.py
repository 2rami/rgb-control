import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import kasadesk_bridge as bridge


class BridgeTests(unittest.TestCase):
    def test_scoped_grant_and_color(self):
        token = "a" * 43
        with TemporaryDirectory() as tmp, patch.object(bridge, "ROOT", Path(tmp)), patch.object(bridge, "fetch") as fetch:
            request = {"v": 1, "token": token, "op": "color", "spot": "top2", "color": "FF8800"}
            with self.assertRaises(PermissionError):
                bridge.dispatch(request)
            grants = Path(tmp) / "grants"
            grants.mkdir()
            (grants / hashlib.sha256(token.encode()).hexdigest()).touch()
            for update in ({"spot": "pump"}, {"op": "/api/kraken"}, {"color": "#bad"}):
                with self.assertRaises(ValueError):
                    bridge.dispatch(dict(request, **update))
            fetch.assert_not_called()
            fetch.return_value = b'{"ok":true,"parts":{"colors":{"top2":"ff8800"}}}'
            self.assertEqual(bridge.dispatch(request), {"applied": True})
            fetch.assert_called_once_with("/api/part", {"part": "top2", "color": "ff8800"})

    def test_stale_sensors_and_per_ring_samples(self):
        raw = {"kraken": {"ok": True, "liquid": 0, "status_age": 350}, "connected": True,
               "fans": {"ok": True, "ports": [{"rpm": 1000}], "age": 45},
               "parts": {"map": {"top1":"f00"}, "colors":{"top1":"ffffff"}},
               "fan_colors":{"top1":["000000","12ff12"]}}
        with patch.object(bridge, "fetch", side_effect=[json.dumps(raw), b""]):
            data = bridge.snapshot()
        self.assertEqual(len(data["fans"]), 6)
        self.assertEqual((data["fans"][0]["inner"], data["fans"][0]["outer"]), ("000000","12ff12"))
        self.assertIsNone(data["fans"][0]["rpm"])
        self.assertIsNone(data["liquid"])
        self.assertIsNone(data["lcd"])


if __name__ == "__main__":
    unittest.main()
