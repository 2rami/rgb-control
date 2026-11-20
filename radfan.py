"""라디에이터 팬 - 리안리 유니허브(SL-Infinity)의 팬 세기를 온도에 따라 정한다.

    python radfan.py status      포트별 rpm
    python radfan.py set 70      모든 포트를 70% 고정
    python radfan.py board       메인보드 연동으로 되돌리기
    (대시보드가 돌고 있으면 몇 초 안에 대시보드 설정으로 덮인다 - 그때는 화면에서 바꾼다)

★왜 있나
    NZXT CAM·L-Connect 를 걷어 낸 뒤 이 팬들을 올려 주는 프로그램이 하나도 없어
    게임 중에도 약 600rpm 에 머물렀다. 크라켄 수온이 82도까지 올라 CPU 가 스스로
    클럭을 1.6GHz 까지 깎았고 게임이 끊겼다(2026-11-20). 70% 로 올리자 수온이
    몇 분 만에 54도로 내려오고 클럭이 5.4GHz 로 돌아왔다. 메인보드 연동으로 둬도
    그 600rpm 이었으니 메인보드에 맡기는 것은 답이 아니다.

조명과 같은 장치다
    조명은 OpenRGB 서버가 이 허브에 쏘고, 세기는 여기서 liquidctl 로 보낸다.
    크라켄과 달리 이 허브는 두 프로그램이 같이 열어도 된다 - 조명이 도는 중에
    세기를 바꾸고 rpm 을 읽어 확인했다.

고정 세기는 허브에 남는다
    대시보드가 꺼져도 마지막으로 보낸 세기로 계속 돈다. 그래서 온도를 모르게 되면
    (크라켄 끊김·헛읽기가 이어짐·글카 온도 못 읽음) 낮은 값에 머물지 않게
    SAFE_DUTY 로 올린다. 허브 전원이 나갔다 들어오면 세기를 잊을 수 있어(확인은
    못 함) 같은 값이라도 RESEND_SECONDS 마다 다시 보낸다.
"""

import sys
import time

import curve
import fan

# 이 아래로는 안 내린다. 팬이 서면 라디에이터는 그냥 쇳덩이다.
FAN_FLOOR = 25
FAN_CEIL = 100

# 온도를 모를 때 보내는 세기. 모르는 채 조용히 두는 것이 이번 사고의 원인이었다.
SAFE_DUTY = 80

# 수온(크라켄) -> 위·후면 팬. 지금 시스템은 쉬면 30도 안팎, 게임 중 70% 고정에서
# 50도 아래로 내려갔다. 냉각수는 60도 아래에서 쓰는 것이라 그 전에 100% 가 된다.
LIQUID_CURVE = [[30, 30], [40, 45], [48, 70], [55, 100]]

# 글카 온도(nvidia-smi) -> 글카 라디에이터 팬. 글카는 따로 수랭이라 크라켄 수온과
# 상관이 없다. 칩 온도라 수온보다 훨씬 빨리 오르내린다.
GPU_CURVE = [[45, 30], [60, 45], [70, 70], [78, 100]]

# 케이스 그림에서 글카 라디에이터에 붙은 자리. 나머지 자리는 수온을 따른다.
GPU_SPOTS = ("right1", "right2")

# 올릴 때는 바로 올리고, 내릴 때는 한 번에 이만큼씩만 내린다(한 번 = TICK).
# 게임을 잠깐 쉴 때마다 팬이 울컥 내려갔다 올라오면 그 소리가 더 거슬린다.
DOWN_STEP = 2
TICK = 2.0
RESEND_SECONDS = 60.0

# 수온을 이보다 오래 못 읽었으면 모르는 것으로 본다. 크라켄은 4초마다 읽는다.
STALE_SECONDS = 20.0

MODES = ("curve", "fixed", "board")


def port_sources(layout_map):
    """포트마다 어느 온도를 따를지. 자리 배치(layout.json)에서 정한다.

    한 포트에 둘이 섞여 있으면 둘 중 센 쪽을 쓴다. 아무 자리도 안 맞춰진
    포트는 수온을 따른다.
    """
    out = [set() for _ in range(fan.PORTS)]
    for spot, slot in (layout_map or {}).items():
        ps = fan.parse_slot(slot)
        if ps:
            out[ps[0]].add("gpu" if spot in GPU_SPOTS else "liquid")
    return [sorted(s) or ["liquid"] for s in out]


def plan(cfg, temps, sources, prev):
    """포트마다 이번에 보낼 세기와, 곡선이 원하는 세기.

    cfg     팬 설정(mode·duty·liquid_curve·gpu_curve)
    temps   {"liquid": 수온|None, "gpu": 글카 온도|None} - None 은 모른다는 뜻
    sources port_sources() 의 결과
    prev    포트마다 지난번에 보낸 세기(없으면 None)

    돌려주는 것: [{"duty", "target", "unknown"}...]. board 모드면 빈 목록.
    """
    mode = cfg.get("mode")
    if mode == "board":
        return []
    out = []
    for port, srcs in enumerate(sources):
        unknown = []
        if mode == "fixed":
            target = cfg.get("duty", SAFE_DUTY)
        else:
            wants = []
            for s in srcs:
                t = temps.get(s)
                if t is None:
                    unknown.append(s)
                    wants.append(SAFE_DUTY)
                else:
                    wants.append(curve.at(cfg[s + "_curve"], t))
            target = max(wants)
        target = int(round(max(FAN_FLOOR, min(FAN_CEIL, target))))
        duty = target
        last = prev[port] if port < len(prev) else None
        if mode == "curve" and last is not None and target < last:
            duty = max(target, last - DOWN_STEP)
        out.append({"duty": duty, "target": target, "unknown": unknown})
    return out


class Hub:
    """허브 연결 하나. with 문으로 쓴다."""

    def __init__(self):
        self.dev = None

    def __enter__(self):
        # liquidctl 은 여기서 부른다. 곡선 검사만 하는 쪽(settings.py)이
        # 이 파일을 불러도 USB 를 건드리지 않게.
        from liquidctl.driver.lianli_uni import LianLiUni
        found = list(LianLiUni.find_supported_devices())
        if not found:
            raise LookupError("리안리 유니허브를 못 찾았다")
        self.dev = found[0]
        self.dev.connect()
        return self

    def __exit__(self, *exc):
        if self.dev is not None:
            try:
                self.dev.disconnect()
            except Exception:
                pass
        self.dev = None

    def set_duty(self, port, duty):
        """포트(0~3) 하나의 세기를 고정한다. 허브는 고정 모드로 바뀐다."""
        duty = int(max(FAN_FLOOR, min(FAN_CEIL, duty)))
        self.dev.set_fixed_speed(port + 1, duty)
        return duty

    def board(self):
        """모든 포트를 메인보드 PWM 연동으로 되돌린다."""
        self.dev.initialize()

    def rpm(self):
        """포트별 rpm. 팬이 없거나 회전수 선이 안 꽂힌 포트는 0 이다."""
        return [int(v) for _, v, _ in self.dev.get_status()]


def main():
    args = sys.argv[1:]
    cmd = args[0] if args else "status"
    with Hub() as hub:
        if cmd == "set" and len(args) > 1:
            for port in range(fan.PORTS):
                hub.set_duty(port, float(args[1]))
            time.sleep(3)
        elif cmd == "board":
            hub.board()
            time.sleep(3)
        elif cmd != "status":
            print(__doc__)
            return 1
        print("  ".join(f"포트{i} {r}rpm" for i, r in enumerate(hub.rpm())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
