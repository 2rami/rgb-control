"""Philips Hue 방 조명. Hue 앱·계정·클라우드 없이 브리지에 바로 붙는다.

브리지는 같은 공유기 안에서 HTTPS 로 말한다(CLIP v2). 처음 한 번 브리지 가운데
버튼을 누르고 키를 받으면(pair) 그 뒤로는 그 키 하나로 방·조명·장면을 다룬다.
키와 브리지 주소는 hue.json 에 둔다. 공개 레포라 .gitignore 에 넣어 뒀다.

인증서 검증은 끄지 않는다. 브리지 인증서는 공인 기관이 아니라 Signify(Hue)의
자체 루트가 서명했고, 이름(CN)이 주소가 아니라 브리지 id 다. 그래서 그 루트
하나만 믿고 이름은 브리지 id 로 맞춘다. 주소가 바뀌어도 id 는 안 바뀐다.

  python hue.py                    방·구역·조명·장면과 지금 상태
  python hue.py pair 192.168.0.3   브리지 버튼을 누르면 키를 받는다 (한 번만)
  python hue.py host 192.168.0.9   브리지 주소가 바뀌었을 때 (키는 그대로)
  python hue.py on 거실            켜기. off 는 끄기. 이름은 방·구역·조명 어느 것이든
  python hue.py bri 거실 40        밝기 1~100
  python hue.py color 거실 ff8800  색
  python hue.py kelvin 거실 2700   색 온도
  python hue.py scene 거실 휴식    장면
"""

import http.client
import json
import os
import pathlib
import re
import socket
import ssl
import sys
import threading
import time

SAVE = pathlib.Path(__file__).with_name("hue.json")

# Signify 가 브리지 인증서에 서명하는 루트(CN=root-bridge, 2038 년까지).
# Hue 개발자 문서 "Using HTTPS" 에 실린 것이고, 우리 브리지(BSB002)가 내미는
# 인증서가 이 열쇠의 서명으로 검증되는 것을 확인했다. 믿는 뿌리라 직접 대조할 수 있게
# 지문을 적어 둔다 (sha256):
# F0:BD:8E:65:09:E8:2F:77:4D:63:BC:00:9D:53:88:C9:69:FE:3D:CF:7D:6D:54:1D:63:51:B7:2B:89:8D:8A:CF
HUE_ROOT = """-----BEGIN CERTIFICATE-----
MIICMjCCAdigAwIBAgIUO7FSLbaxikuXAljzVaurLXWmFw4wCgYIKoZIzj0EAwIw
OTELMAkGA1UEBhMCTkwxFDASBgNVBAoMC1BoaWxpcHMgSHVlMRQwEgYDVQQDDAty
b290LWJyaWRnZTAiGA8yMDE3MDEwMTAwMDAwMFoYDzIwMzgwMTE5MDMxNDA3WjA5
MQswCQYDVQQGEwJOTDEUMBIGA1UECgwLUGhpbGlwcyBIdWUxFDASBgNVBAMMC3Jv
b3QtYnJpZGdlMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEjNw2tx2AplOf9x86
aTdvEcL1FU65QDxziKvBpW9XXSIcibAeQiKxegpq8Exbr9v6LBnYbna2VcaK0G22
jOKkTqOBuTCBtjAPBgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBhjAdBgNV
HQ4EFgQUZ2ONTFrDT6o8ItRnKfqWKnHFGmQwdAYDVR0jBG0wa4AUZ2ONTFrDT6o8
ItRnKfqWKnHFGmShPaQ7MDkxCzAJBgNVBAYTAk5MMRQwEgYDVQQKDAtQaGlsaXBz
IEh1ZTEUMBIGA1UEAwwLcm9vdC1icmlkZ2WCFDuxUi22sYpLlwJY81Wrqy11phcO
MAoGCCqGSM49BAMCA0gAMEUCIEBYYEOsa07TH7E5MJnGw557lVkORgit2Rm1h3B2
sFgDAiEA1Fj/C3AN5psFMjo0//mrQebo0eKd3aWRx+pQY08mk48=
-----END CERTIFICATE-----
"""

# 끊긴 뒤 다시 붙어 보는 간격.
RETRY_SECONDS = 10.0
# 벽 스위치나 다른 앱이 바꾼 것을 알아채는 간격.
POLL_SECONDS = 5.0
# 방 단위 명령은 지그비 방송으로 나가서 브리지가 1초에 하나쯤만 감당한다(Hue 권고).
# 더 보내면 밀리거나 버려진다. 사람이 시킨 것도 색 따라가기도 이 간격을 같이 쓴다.
SEND_SECONDS = 1.0
TICK = 0.25
# PC 색이 이만큼(CIE xy 거리)은 달라져야 다시 보낸다. 눈에 안 보이는 흔들림까지 보내지 않는다.
XY_STEP = 0.005
# 이보다 어두운 PC 색은 색상이 숫자 잡음이다. 끈 조명(검정)도 여기 걸려서 방은 마지막 색에 머문다.
DIM = 24
# 브리지가 받는 색 온도는 153~500 미레드다. 켈빈으로 2000~6536.
KELVIN_LO, KELVIN_HI = 2000, 6536
FOLLOW_LIMIT = 64

KINDS = ("room", "zone", "light", "grouped_light", "scene")
# 켜짐·밝기·색이 실린 것. 평소에는 이것만 읽는다. 방·장면 구성은 드물게 바뀌는데
# 장면 목록이 읽는 양의 3분의 2 다(방 2개·장면 14개에서 37KB 중 25KB).
LIVE = ("light", "grouped_light")
SHAPE_SECONDS = 30.0

_HEX = re.compile(r"[0-9a-fA-F]{6}")
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_SHAPES = {
    "host": re.compile(r"[0-9A-Za-z.:\-]{1,100}"),
    "id": re.compile(r"[0-9a-f]{16}"),
    "key": re.compile(r"[0-9A-Za-z\-]{20,80}"),
    "clientkey": re.compile(r"[0-9A-Fa-f]{32}"),
}


# ------------------------------------------------------------------ 적어 두기

def _clean(raw):
    """아는 이름만, 아는 모양일 때만 남긴다.

    settings.py 와 같은 까닭이다. 깨진 파일이나 손으로 고친 값 하나 때문에
    대시보드가 못 뜨면 조명이 통째로 죽는다.
    """
    out = {}
    if not isinstance(raw, dict):
        return out
    for name, shape in _SHAPES.items():
        v = raw.get(name)
        if isinstance(v, str) and shape.fullmatch(v):
            out[name] = v
    follow = raw.get("follow")
    if isinstance(follow, list):
        out["follow"] = [v for v in follow
                         if isinstance(v, str) and _UUID.fullmatch(v)][:FOLLOW_LIMIT]
    return out


def load():
    try:
        return _clean(json.loads(SAVE.read_text(encoding="utf-8")))
    except Exception:
        return {}


def save(**changes):
    """적어 둔 것 위에 바뀐 것만 덮는다.

    파일을 다시 읽어서 합친다. 대시보드가 도는 중에 CLI 로 키를 새로 받아도
    대시보드가 들고 있던 옛 키로 되돌려 쓰지 않게 하려는 것이다.
    """
    body = json.dumps(_clean({**load(), **changes}), indent=2)
    tmp = SAVE.with_suffix(".json.tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, SAVE)       # 쓰다 꺼져도 반쪽짜리 키 파일이 남지 않는다


# ------------------------------------------------------------------------ 색

def _num(v, lo, hi):
    # bool 은 파이썬에서 숫자로도 통한다. true 를 밝기 1 로 읽지 않는다.
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x:
        return None
    return max(lo, min(hi, x))


def rgb_of_hex(text):
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def hex_of(rgb):
    return "%02x%02x%02x" % tuple(rgb)


def xy_of(rgb):
    """(r, g, b) 0~255 를 CIE xy 로. 검정은 색이 없어 None.

    브리지는 색을 xy 로만 받는다. 조명마다 낼 수 있는 범위가 달라도 그 안으로
    끌어오는 것은 브리지가 한다.
    """
    r, g, b = (((c / 255 + 0.055) / 1.055) ** 2.4 if c / 255 > 0.04045 else c / 255 / 12.92
               for c in rgb)
    x = 0.4124 * r + 0.3576 * g + 0.1805 * b
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = 0.0193 * r + 0.1192 * g + 0.9505 * b
    total = x + y + z
    if total <= 0:
        return None
    return round(x / total, 4), round(y / total, 4)


def rgb_of(xy):
    """xy 를 가장 밝게 낸 (r, g, b). 화면에 칠할 색이다 - 밝기는 따로 다닌다."""
    x, y = xy
    if y <= 0:
        return 255, 255, 255
    big_x, big_z = x / y, (1 - x - y) / y
    lin = (3.2406 * big_x - 1.5372 - 0.4986 * big_z,
           -0.9689 * big_x + 1.8758 + 0.0415 * big_z,
           0.0557 * big_x - 0.2040 + 1.0570 * big_z)
    top = max(max(lin), 1e-9)
    out = []
    for c in lin:
        c = max(0.0, c / top)
        c = 1.055 * c ** (1 / 2.4) - 0.055 if c > 0.0031308 else 12.92 * c
        out.append(round(c * 255))
    return tuple(out)


def clean_change(raw):
    """밖에서 온 바꿈 중 아는 이름·범위만. 못 읽는 것은 조용히 버린다.

    {"on": bool, "brightness": 1~100, "color": "rrggbb", "kelvin": 2000~6536}
    색은 여기서 xy 로 바꿔 든다. 색과 색 온도가 같이 오면 색을 쓴다.
    """
    out = {}
    if isinstance(raw.get("on"), bool):
        out["on"] = raw["on"]
    b = _num(raw.get("brightness"), 1, 100)
    if b is not None:
        out["brightness"] = round(b)
    c = raw.get("color")
    c = c.lstrip("#") if isinstance(c, str) else ""
    xy = xy_of(rgb_of_hex(c)) if _HEX.fullmatch(c) else None
    k = _num(raw.get("kelvin"), KELVIN_LO, KELVIN_HI)
    if xy is not None:
        out["xy"] = xy
    elif k is not None:
        out["kelvin"] = round(k)
    return out


def body_of(change, seconds=None):
    """clean_change 가 준 바꿈을 CLIP v2 요청으로. seconds 는 바뀌는 데 들일 시간."""
    body = {}
    if "on" in change:
        body["on"] = {"on": change["on"]}
    if "brightness" in change:
        body["dimming"] = {"brightness": change["brightness"]}
    if "xy" in change:
        body["color"] = {"xy": {"x": change["xy"][0], "y": change["xy"][1]}}
    if "kelvin" in change:
        body["color_temperature"] = {"mirek": round(1_000_000 / change["kelvin"])}
    if seconds is not None:
        body["dynamics"] = {"duration": round(seconds * 1000)}
    return body


# -------------------------------------------------------------------- 브리지

class HueError(Exception):
    """브리지가 대답은 했는데 거절했다. 연결은 멀쩡하다."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NotPaired(Exception):
    pass


def _context():
    # PROTOCOL_TLS_CLIENT 는 서명 검증과 이름 확인이 켜진 채로 시작한다. 끄지 않는다.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=HUE_ROOT)
    # 브리지 인증서에는 SAN 이 없고 CN 뿐이다. CN 으로 이름을 맞추게 둔다.
    ctx.hostname_checks_common_name = True
    return ctx


class _Https(http.client.HTTPSConnection):
    """주소로 붙되 인증서 이름은 브리지 id 로 확인한다."""

    def __init__(self, host, name, timeout):
        self.tls = _context()
        super().__init__(host, 443, timeout=timeout, context=self.tls)
        self.name = name

    def connect(self):
        http.client.HTTPConnection.connect(self)
        self.sock = self.tls.wrap_socket(self.sock, server_hostname=self.name)


def bridge_id_at(host, timeout=4.0):
    """그 주소에 있는 브리지의 id. 인증서에서 읽는다.

    Hue 루트가 서명한 인증서만 받으니 주소를 가로챈 쪽이 id 를 지어낼 수 없다.
    """
    ctx = _context()
    # 이름을 알아내는 중이라 이름 확인만 뺀다. 서명 검증(CERT_REQUIRED)은 그대로다.
    ctx.check_hostname = False
    with socket.create_connection((host, 443), timeout) as raw:
        with ctx.wrap_socket(raw) as s:
            subject = dict(part[0] for part in s.getpeercert()["subject"])
    return subject["commonName"]


def _why(data):
    if isinstance(data, dict):
        return " / ".join(str(e.get("description", "")) for e in data.get("errors") or []
                          if isinstance(e, dict))
    return ""


class Bridge:
    """브리지와의 HTTPS 연결 하나. 살려 두고 다시 쓴다 - 요청마다 TLS 악수를 새로 하면 느리다."""

    def __init__(self, host, bridge_id, key="", timeout=4.0):
        self.host, self.id, self.key, self.timeout = host, bridge_id, key, timeout
        self.conn = None
        self.got = {}

    def close(self):
        conn, self.conn = self.conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def request(self, method, path, body=None):
        payload = None if body is None else json.dumps(body)
        headers = {"hue-application-key": self.key} if self.key else {}
        if payload:
            headers["Content-Type"] = "application/json"
        while True:
            fresh = self.conn is None
            if fresh:
                self.conn = _Https(self.host, self.id, self.timeout)
            try:
                self.conn.request(method, path, payload, headers)
                reply = self.conn.getresponse()
                raw = reply.read()
                break
            except (OSError, http.client.HTTPException):
                self.close()
                # 한참 쉰 연결은 브리지가 먼저 끊는다. 쓰던 연결에서 난 실패만 새 연결로 한 번 더 한다.
                if fresh:
                    raise
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = None
        if reply.status >= 400:
            raise HueError(reply.status, _why(data) or f"HTTP {reply.status}")
        return data

    def read(self, kinds=KINDS):
        """방·구역마다 묶은 지금 상태. kinds 만 새로 받고 나머지는 지난번에 받은 것을 쓴다."""
        for kind in kinds:
            self.got[kind] = self.request("GET", f"/clip/v2/resource/{kind}")["data"]
        return rooms_of(self.got)

    def set(self, kind, rid, change, seconds=None):
        """kind 는 light(조명 하나) 나 grouped_light(방·구역)."""
        self.request("PUT", f"/clip/v2/resource/{kind}/{rid}", body_of(change, seconds))

    def recall(self, scene_id):
        self.request("PUT", f"/clip/v2/resource/scene/{scene_id}", {"recall": {"action": "active"}})


def open_bridge():
    cfg = load()
    if not all(cfg.get(k) for k in ("host", "id", "key")):
        raise NotPaired("브리지 키가 없다 - python hue.py pair <브리지 주소>")
    return Bridge(cfg["host"], cfg["id"], cfg["key"])


def pair(host, seconds=60.0, say=print):
    """브리지 버튼이 눌릴 때까지 되풀이해 키를 달라고 한다. 받았으면 True.

    키는 hue.json 에만 적고 화면에는 찍지 않는다.
    """
    bridge_id = bridge_id_at(host)
    bridge = Bridge(host, bridge_id)
    # 브리지가 받는 이름은 "앱#기기" 이고 기기 쪽은 19자까지다.
    name = "rgb-control#" + socket.gethostname().lower()[:19]
    say(f"브리지 {bridge_id} ({host}) - 가운데 둥근 버튼을 눌러 주세요. {seconds:.0f}초 기다립니다.")
    deadline = time.monotonic() + seconds
    try:
        while True:
            reply = bridge.request("POST", "/api", {"devicetype": name, "generateclientkey": True})
            first = reply[0] if isinstance(reply, list) and reply else {}
            got = first.get("success")
            if got:
                save(host=host, id=bridge_id, key=got["username"], clientkey=got.get("clientkey", ""))
                say(f"키를 받아 {SAVE.name} 에 적었다.")
                return True
            error = first.get("error") or {}
            # 101 = 아직 버튼을 안 눌렀다. 그것만 기다릴 일이고 나머지는 기다려도 안 풀린다.
            if error.get("type") != 101:
                raise HueError(200, str(error.get("description") or reply))
            if time.monotonic() >= deadline:
                say("버튼이 안 눌린 채 시간이 다 됐다.")
                return False
            time.sleep(2.0)
    finally:
        bridge.close()


# ------------------------------------------------------------ 방마다 묶기

def _light(raw):
    xy = (raw.get("color") or {}).get("xy")
    ct = raw.get("color_temperature") or {}
    mirek = ct.get("mirek") if ct.get("mirek_valid") else None
    return {
        "id": raw["id"],
        "name": raw["metadata"]["name"],
        "on": raw["on"]["on"],
        "brightness": round(raw["dimming"]["brightness"]) if "dimming" in raw else None,
        "color": hex_of(rgb_of((xy["x"], xy["y"]))) if xy else None,
        "kelvin": round(1_000_000 / mirek) if mirek else None,
    }


def _kelvin_range(raws):
    """그 조명들이 낼 수 있는 색 온도 범위. 하나도 못 내면 None."""
    spans = [(raw["color_temperature"].get("mirek_schema") or {}) for raw in raws
             if "color_temperature" in raw]
    if not spans:
        return None
    return [round(1_000_000 / max(s.get("mirek_maximum", 500) for s in spans)),
            round(1_000_000 / min(s.get("mirek_minimum", 153) for s in spans))]


def rooms_of(got):
    """브리지의 자원 목록을 방·구역마다 묶는다. 화면과 CLI 가 같은 모양을 쓴다."""
    groups = {g["id"]: g for g in got["grouped_light"]}
    out = []
    for kind in ("room", "zone"):
        for area in sorted(got[kind], key=lambda a: a["metadata"]["name"]):
            gid = next((s["rid"] for s in area.get("services", [])
                        if s.get("rtype") == "grouped_light"), None)
            if gid not in groups:
                continue
            # 방은 기기를, 구역은 조명을 가리킨다. 조명은 자기 기기를 owner 로 안다.
            members = {c["rid"] for c in area.get("children", [])}
            raws = [l for l in got["light"]
                    if l["id"] in members or l["owner"]["rid"] in members]
            lights = [_light(l) for l in raws]
            # 방의 색은 켜진 조명들의 것이다. 다 꺼져 있으면 꺼지기 전 색을 보인다.
            lit = [(l, raw) for l, raw in zip(lights, raws) if l["on"]] or list(zip(lights, raws))
            colors = [rgb_of_hex(l["color"]) for l, _ in lit if l["color"]]
            # 색 온도를 낼 수 있는 조명이 모두 색 온도로 켜져 있을 때만 방의 색 온도를 말한다.
            kelvins = [l["kelvin"] for l, raw in lit if "color_temperature" in raw]
            group = groups[gid]
            out.append({
                "id": area["id"],
                "kind": kind,
                "name": area["metadata"]["name"],
                "group": gid,
                "on": group["on"]["on"],
                "brightness": round(group["dimming"]["brightness"]) if "dimming" in group else None,
                "color": hex_of([round(sum(c[i] for c in colors) / len(colors)) for i in range(3)])
                         if colors else None,
                "kelvin": round(sum(kelvins) / len(kelvins)) if kelvins and all(kelvins) else None,
                "can_color": any("color" in l for l in raws),
                "kelvin_range": _kelvin_range(raws),
                "lights": lights,
                "scenes": sorted(({"id": s["id"], "name": s["metadata"]["name"],
                                   "active": (s.get("status") or {}).get("active", "inactive") != "inactive"}
                                  for s in got["scene"] if s["group"]["rid"] == area["id"]),
                                 key=lambda s: s["name"]),
            })
    return out


# ---------------------------------------------------------------- 대시보드 쪽

def _remember_follow(ids):
    try:
        save(follow=ids)
    except Exception:
        pass        # 못 적어도 이번 실행에서는 그대로 따라간다


class Rooms:
    """대시보드 쪽. 브리지 연결은 run() 을 도는 스레드 하나만 만진다.

    화면(Flask)과 조명 스레드는 하고 싶은 것만 적어 두고 바로 돌아간다. 브리지가
    대답이 없을 때 그 둘까지 같이 멈춰 서면 PC 조명이 굳기 때문이다.

    보내는 것은 1초에 하나다(SEND_SECONDS). 밝기 막대를 끌면 요청이 수십 번
    오는데, 방마다 마지막 값만 남겨 그 한 번에 실어 보낸다.
    """

    def __init__(self, opener=None, clock=time.monotonic, follow=None, remember=None):
        self.opener = opener or open_bridge
        self.clock = clock
        self.remember = remember or _remember_follow
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.bridge = None
        self.rooms = {}         # 방 id -> 마지막으로 읽은 상태
        self.pending = {}       # 방 id -> 아직 못 보낸 바꿈
        self.follow = set(load().get("follow", []) if follow is None else follow)
        self.followed = {}      # 방 id -> (따라가며 보낸 xy, 보낸 때)
        self.color = None       # PC 조명의 지금 색 (xy)
        self.error = ""
        self.next_try = 0.0
        self.read_at = 0.0
        self.shape_at = 0.0
        self.sent_at = float("-inf")

    # ------------------------------------------------- 다른 스레드가 부르는 것

    def show(self, rgb):
        """PC 조명의 지금 색. 따라가기를 켠 방만 이 색으로 간다.

        색만 따라간다. 방을 켜거나 끄지 않고 밝기도 건드리지 않는다.
        """
        xy = xy_of(rgb) if max(rgb) >= DIM else None
        if xy is not None:
            with self.lock:
                self.color = xy

    def command(self, data):
        """화면에서 온 한 줄을 적어 둔다. (됐나, 안 된 까닭) 을 준다.

        {"room": 방 id, "on": bool, "brightness": 1~100, "color": "rrggbb",
         "kelvin": K, "scene": 장면 id, "follow": bool} - room 말고는 바꿀 것만.
        """
        data = data if isinstance(data, dict) else {}
        rid, scene, follow = data.get("room"), data.get("scene"), data.get("follow")
        follow = follow if isinstance(follow, bool) else None
        with self.lock:
            room = self.rooms.get(rid) if isinstance(rid, str) else None
            if room is None:
                return False, "모르는 방"
            change = clean_change(data)
            if not room["can_color"]:
                change.pop("xy", None)
            if room["kelvin_range"] is None:
                change.pop("kelvin", None)
            elif "kelvin" in change:
                lo, hi = room["kelvin_range"]
                change["kelvin"] = max(lo, min(hi, change["kelvin"]))
            if isinstance(scene, str) and any(s["id"] == scene for s in room["scenes"]):
                change = {"scene": scene}
            if not change and follow is None:
                return False, "바꿀 것이 없다"
            if change and self.bridge is None:
                return False, self.error or "브리지에 아직 안 붙었다"
            if follow and not room["can_color"]:
                return False, "색을 내는 조명이 없는 방이다"

            # 손으로 색을 골랐는데 1초 뒤 PC 색이 덮어쓰면 고른 것이 무시된 것처럼 보인다.
            if follow is None and change.keys() & {"xy", "kelvin", "scene"}:
                follow = False
            was = rid in self.follow
            if follow is not None:
                (self.follow.add if follow else self.follow.discard)(rid)
                self.followed.pop(rid, None)
            follow_changed = (rid in self.follow) != was
            follow_now = sorted(self.follow)

            if "scene" in change:
                # 장면이 전부 정하므로 그 방의 밀린 것은 버린다.
                self.pending[rid] = change
            elif change:
                # 꺼진 방의 밝기·색을 만지면 켜려는 것이다.
                if change.keys() & {"brightness", "xy", "kelvin"}:
                    change.setdefault("on", True)
                waiting = self.pending.setdefault(rid, {})
                if "xy" in change:
                    waiting.pop("kelvin", None)
                if "kelvin" in change:
                    waiting.pop("xy", None)
                waiting.update(change)
        # 파일 쓰기는 느리다. 잠근 채로 하면 조명 스레드의 show() 가 그동안 선다.
        if follow_changed:
            self.remember(follow_now)
        self.wake.set()
        return True, ""

    def snapshot(self):
        """/api/state 에 실을 것. 아직 못 보낸 바꿈은 이미 된 것처럼 보인다.

        안 그러면 막대를 끄는 동안 0.5초마다 브리지의 옛 값으로 되돌아가 튄다.
        """
        with self.lock:
            rooms = []
            for room in self.rooms.values():
                room = dict(room, follow=room["id"] in self.follow)
                waiting = self.pending.get(room["id"], {})
                for name in ("on", "brightness", "kelvin"):
                    if name in waiting:
                        room[name] = waiting[name]
                sent = self.followed.get(room["id"])
                xy = waiting.get("xy") or (sent[0] if sent else None)
                if xy:
                    room["color"] = hex_of(rgb_of(xy))
                rooms.append(room)
            return {"ok": self.bridge is not None, "error": self.error, "rooms": rooms}

    # ------------------------------------------------------ run() 스레드만 쓰는 것

    def _fail(self, error, now):
        bridge, self.bridge = self.bridge, None
        if bridge is not None:
            bridge.close()
        with self.lock:
            # 한참 뒤 다시 붙었을 때 묵은 명령이 뒤늦게 나가면 안 된다.
            self.pending.clear()
            self.followed.clear()
            self.error = str(error) or type(error).__name__
        self.next_try = now + RETRY_SECONDS

    def _connect(self, now):
        if now < self.next_try:
            return False
        bridge = None
        try:
            bridge = self.opener()
            rooms = bridge.read()
        except Exception as e:
            if bridge is not None:
                bridge.close()
            self._fail(e, now)
            return False
        self.bridge = bridge
        self.shape_at = now + SHAPE_SECONDS
        self._took(rooms, now)
        return True

    def _took(self, rooms, now, sent=None):
        """새로 읽은 상태를 들인다. sent 는 방금 보낸 (방 id, 바꿈) - 이제 밀린 것이 아니다."""
        with self.lock:
            self.rooms = {r["id"]: r for r in rooms}
            self.error = self.error if sent and self.error else ""
            for rid in list(self.pending):
                if rid not in self.rooms:
                    del self.pending[rid]
            if sent:
                rid, change = sent
                waiting = self.pending.get(rid, {})
                # 보내는 사이에 또 바뀐 값은 남겨 둔다.
                for name, value in change.items():
                    if waiting.get(name) == value:
                        del waiting[name]
                if not waiting:
                    self.pending.pop(rid, None)
            # 꺼진 방은 다시 켜질 때 색을 새로 받아야 한다.
            for rid in list(self.followed):
                if rid not in self.rooms or not self.rooms[rid]["on"]:
                    del self.followed[rid]
        self.read_at = now + POLL_SECONDS

    def _next(self):
        """이번에 보낼 것 하나: (방 id, 바꿈, 들일 시간). 사람이 시킨 것이 먼저다."""
        with self.lock:
            for rid, change in self.pending.items():
                # 장면은 자원이 달라 따로 나간다. 같이 밀린 밝기 등은 다음 차례에.
                only = {"scene": change["scene"]} if "scene" in change else dict(change)
                return rid, only, None
            if self.color is None:
                return None
            late = []
            for rid in self.follow:
                room = self.rooms.get(rid)
                if room is None or not room["on"] or not room["can_color"]:
                    continue
                xy, at = self.followed.get(rid, (None, float("-inf")))
                if xy is None or abs(xy[0] - self.color[0]) + abs(xy[1] - self.color[1]) > XY_STEP:
                    late.append((at, rid))
            if not late:
                return None
            # 방이 여럿이면 돌아가며 보낸다. 차례가 그만큼 뜸해지니 그 사이를 천천히 건너가게 한다.
            return min(late)[1], {"xy": self.color}, SEND_SECONDS * len(late)

    def _send(self, rid, change, seconds, now):
        room = self.rooms[rid]
        try:
            if "scene" in change:
                self.bridge.recall(change["scene"])
            else:
                self.bridge.set("grouped_light", room["group"], change, seconds)
        except HueError as e:
            # 키가 안 통하면 다시 붙어도 소용없다. 끊긴 것으로 치고 까닭을 보인다.
            if e.status in (401, 403):
                raise
            with self.lock:
                self.error = f"브리지가 거절했다: {e}"
        if seconds is not None:
            with self.lock:
                self.followed[rid] = (change["xy"], now)

    def step(self):
        """한 바퀴: 붙고 -> 밀린 것 하나 보내고 -> 때가 됐으면 상태를 읽는다."""
        now = self.clock()
        if self.bridge is None and not self._connect(now):
            return
        try:
            job = self._next() if now - self.sent_at >= SEND_SECONDS else None
            mine = None
            if job:
                rid, change, seconds = job
                self.sent_at = now
                self._send(rid, change, seconds, now)
                # 색 따라가기는 보낼 때마다 다시 읽지 않는다. 색이 도는 효과면 초마다 읽게 된다.
                mine = (rid, change) if seconds is None else None
            if mine or now >= self.read_at:
                # 내가 보낸 뒤에는 어느 장면이 켜져 있는지도 바뀐다. 그때와 가끔만 전부 읽는다.
                whole = mine is not None or now >= self.shape_at
                rooms = self.bridge.read(KINDS if whole else LIVE)
                if whole:
                    self.shape_at = now + SHAPE_SECONDS
                self._took(rooms, now, mine)
        except Exception as e:
            self._fail(e, now)

    def run(self, say=None):
        """끊겨도 계속 되살아나는 바깥 루프. 붙고 끊긴 것만 한 번씩 적는다."""
        told = None
        while True:
            self.step()
            line = "휴 브리지 붙음" if self.bridge is not None else f"휴 브리지: {self.error}"
            if say and line != told:
                told = line
                say(line)
            self.wake.wait(TICK)
            self.wake.clear()


def routes(rooms):
    """대시보드에 꽂을 라우트. dashboard.py 를 불러오지 않고도 시험할 수 있게 여기 둔다."""
    from flask import Blueprint, jsonify, request

    bp = Blueprint("hue", __name__)

    @bp.route("/api/hue", methods=["POST"])
    def api_hue():
        ok, message = rooms.command(request.get_json(force=True, silent=True))
        return jsonify({"ok": ok, "message": message, "hue": rooms.snapshot()})

    return bp


# ----------------------------------------------------------------------- CLI

def _line(item):
    bits = ["켜짐" if item["on"] else "꺼짐"]
    if item["brightness"] is not None:
        bits.append(f"{item['brightness']}%")
    if item["color"]:
        bits.append("#" + item["color"])
    if item["kelvin"]:
        bits.append(f"{item['kelvin']}K")
    return f"{item['name']}  " + " ".join(bits)


def show_rooms(rooms):
    if not rooms:
        print("방이 없다")
    for room in rooms:
        print(f"[{'방' if room['kind'] == 'room' else '구역'}] {_line(room)}")
        for light in room["lights"]:
            print(f"    {_line(light)}")
        if room["scenes"]:
            print("    장면: " + ", ".join(s["name"] + ("*" if s["active"] else "")
                                         for s in room["scenes"]))


def _named(items, name):
    """이름이 같은 것 하나. 없으면 이름에 그 말이 든 것 하나."""
    want = name.casefold()
    hit = ([i for i in items if i["name"].casefold() == want]
           or [i for i in items if want in i["name"].casefold()])
    if len(hit) > 1:
        raise SystemExit(f"'{name}' 이 여럿이다: " + ", ".join(i["name"] for i in hit))
    return hit[0] if hit else None


# 명령 -> 받는 인자 수
COMMANDS = {"list": 0, "on": 1, "off": 1, "bri": 2, "color": 2, "kelvin": 2, "scene": 2}


def main(argv):
    # 방 이름에 콘솔 글자표에 없는 글자가 있어도 죽지 않게.
    sys.stdout.reconfigure(errors="replace")
    cmd, args = (argv[0], argv[1:]) if argv else ("list", [])
    if cmd == "pair":
        host = args[0] if args else load().get("host")
        if not host:
            raise SystemExit("python hue.py pair <브리지 주소>")
        return 0 if pair(host, float(args[1]) if len(args) > 1 else 60.0) else 1
    if cmd == "host" and len(args) == 1:
        save(host=args[0], id=bridge_id_at(args[0]))
        cmd, args = "list", []
    if COMMANDS.get(cmd) != len(args):
        raise SystemExit(__doc__)
    try:
        bridge = open_bridge()
    except NotPaired as e:
        raise SystemExit(str(e))
    try:
        rooms = bridge.read()
        if cmd != "list":
            room = _named(rooms, args[0])
            # 방·구역에 없는 이름이면 조명에서 찾는다. 조명은 방과 구역에 겹쳐 나온다.
            light = None if room else _named(
                list({l["id"]: l for r in rooms for l in r["lights"]}.values()), args[0])
            if not room and not light:
                raise SystemExit(f"'{args[0]}' 을 못 찾았다")
            if cmd == "scene":
                scene = _named(room["scenes"], args[1]) if room else None
                if not scene:
                    raise SystemExit(f"'{args[0]}' 에 '{args[1]}' 장면이 없다")
                bridge.recall(scene["id"])
            else:
                name = {"bri": "brightness", "color": "color", "kelvin": "kelvin"}.get(cmd)
                change = clean_change({name: args[1]} if name else {"on": cmd == "on"})
                if not change:
                    raise SystemExit(f"'{args[1]}' 을 못 읽었다")
                if room:
                    bridge.set("grouped_light", room["group"], change)
                else:
                    bridge.set("light", light["id"], change)
            rooms = bridge.read()
        show_rooms(rooms)
    finally:
        bridge.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (HueError, OSError, http.client.HTTPException) as e:
        sys.exit(f"브리지와 말하지 못했다: {e}")
