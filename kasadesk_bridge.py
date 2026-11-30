"""KasaDesk RGB protocol v1 over an authenticated SSH session."""
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

ROOT = Path.home() / ".kasadesk-rgb"
SPOTS = ("top1", "top2", "top3", "left1", "right1", "right2")
COLOR_PARTS = SPOTS + ("speaker",)
COLOR = re.compile(r"[0-9a-fA-F]{6}")
SLOT = re.compile(r"f([0-3])[0-2]")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


HTTP = build_opener(ProxyHandler({}), NoRedirect())


def fetch(route, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = Request("http://127.0.0.1:5000" + route, data=data, headers={"Content-Type": "application/json"})
    with HTTP.open(req, timeout=3) as res:
        limit = 256 * 1024 if route == "/api/lcd.jpg" else 1024 * 1024
        content = res.read(limit + 1)
        if len(content) > limit:
            raise ValueError("oversized response")
        return content


def color(value):
    if isinstance(value, str) and COLOR.fullmatch(value.lstrip("#")):
        return value.lstrip("#").lower()
    return None


def number(value):
    if type(value) in (int, float) and math.isfinite(value):
        return value
    return None


def speaker(raw, colors):
    info = raw.get("speaker")
    if isinstance(info, dict):
        present = info.get("present") is True
        sent = color(info.get("sent")) if present else None
    else:
        # 스피커 키가 없는 옛 대시보드. 장치 목록으로 있는지만 알고, 나가는 색은 모른다.
        present = any(isinstance(d, dict) and d.get("type") == "SPEAKER" for d in raw.get("devices", []))
        sent = None
    return {"present": present, "color": sent, "fixed": color(colors.get("speaker"))}


def snapshot():
    raw = json.loads(fetch("/api/state"))
    parts, kraken, fans = (raw.get(k, {}) for k in ("parts", "kraken", "fans"))
    colors = parts.get("colors", {})
    zones = {z.get("zone"): color(z.get("hex")) for z in raw.get("zones", [])}
    ports = fans.get("ports", [])
    status = []
    for spot in SPOTS:
        mapped = SLOT.fullmatch(str(parts.get("map", {}).get(spot, "")))
        port = int(mapped[1]) if mapped else None
        fixed = color(colors.get(spot))
        rings = [color(colors.get(spot + suffix)) or fixed or
                 (zones.get(port * 2 + ring) if port is not None else None)
                 for ring, suffix in enumerate(("#in", "#out"))]
        sample = raw.get("fan_colors", {}).get(spot)
        if isinstance(sample, list) and len(sample) == 2 and all(color(c) for c in sample):
            rings = [color(c) for c in sample]
        age = number(fans.get("age"))
        rpm = (number(ports[port].get("rpm")) if fans.get("ok") and age is not None and age < 15
               and port is not None and port < len(ports) else None)
        status.append({"spot": spot, "inner": rings[0], "outer": rings[1], "fixed": fixed,
                       "rpm": rpm, "mapped": mapped is not None})
    age = number(kraken.get("status_age"))
    fresh = kraken.get("ok") and age is not None and age < 15
    lcd = None
    try:
        jpg = fetch("/api/lcd.jpg")
        if jpg.startswith(b"\xff\xd8"):
            lcd = base64.b64encode(jpg).decode("ascii")
    except (OSError, ValueError, HTTPError):
        pass
    return {"connected": bool(raw.get("connected")), "fans": status, "lcd": lcd,
            "speaker": speaker(raw, colors),
            "liquid": number(kraken.get("liquid")) if fresh else None,
            "pump": number(kraken.get("pump_rpm")) if fresh else None,
            "gpu": number((raw.get("gpu") or {}).get("temp"))}


def dispatch(req):
    if not isinstance(req, dict) or req.get("v") != 1:
        raise ValueError("protocol")
    token = req.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise PermissionError
    grant = ROOT / "grants" / hashlib.sha256(token.encode("ascii")).hexdigest()
    if not grant.is_file():
        raise PermissionError
    if req.get("op") == "snapshot":
        return snapshot()
    if req.get("op") != "color" or req.get("spot") not in COLOR_PARTS or "color" not in req:
        raise ValueError("operation")
    value = req["color"]
    if value is not None and (not isinstance(value, str) or not COLOR.fullmatch(value)):
        raise ValueError("color")
    value = value.lower() if value is not None else None
    result = json.loads(fetch("/api/part", {"part": req["spot"], "color": value}))
    if result.get("ok") is not True or color(result["parts"]["colors"].get(req["spot"])) != value:
        raise ValueError("write failed")
    return {"applied": True}


def main():
    if sys.argv[1:] == ["install"]:
        ROOT.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as tmp, Path(__file__).open("rb") as src:
            shutil.copyfileobj(src, tmp)
        os.replace(tmp.name, ROOT / "bridge.py")
        return
    if sys.argv[1:] == ["pair"]:
        grants = ROOT / "grants"
        grants.mkdir(mode=0o700, exist_ok=True)
        token = secrets.token_urlsafe(32)
        (grants / hashlib.sha256(token.encode("ascii")).hexdigest()).touch(mode=0o600, exist_ok=False)
        print(json.dumps({"v": 1, "token": token}))
        return
    if sys.argv[1:]:
        raise SystemExit("usage: kasadesk_bridge.py [install|pair]")
    while line := sys.stdin.buffer.readline(4097):
        if len(line) > 4096 or not line.endswith(b"\n"):
            break
        try:
            reply = {"ok": True, "data": dispatch(json.loads(line))}
        except PermissionError:
            reply = {"ok": False, "error": "unpaired"}
        except (OSError, ValueError, KeyError, TypeError, HTTPError):
            reply = {"ok": False, "error": "dashboard"}
        print(json.dumps(reply, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
