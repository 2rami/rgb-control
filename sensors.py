"""관리자도 프로세스 띄우기도 없이 읽는 센서 - CPU 클럭과 글카 온도.

CPU 클럭
psutil.cpu_freq() 는 윈도우에서 기준 클럭(3.4GHz)만 돌려줘서 쓸모가 없다.
성능 카운터의 코어별 % Processor Performance(기준 클럭 대비)를 읽는다 -
관리자도 드라이버도 필요 없다.

★코어 전체 평균이 아니라 「일하는 코어」의 클럭을 본다. 열 때문에 클럭이
깎일 때(2026-11-20, 라디에이터 팬 600rpm) 바쁜 P코어만 1.6~1.9GHz 로 떨어지고
노는 코어는 높은 값을 그대로 말해서, 평균은 멀쩡해 보였다. 그래서 코어마다
바쁜 만큼 무게를 줘서 평균한다.
"""

import ctypes
import threading
import time

PERF = r"\Processor Information(*)\% Processor Performance"
UTIL = r"\Processor Information(*)\% Processor Utility"
BASE = r"\Processor Information(*)\Processor Frequency"

# 코어 몇 개 몫은 바빠야 클럭이 낮은 것을 제한으로 본다. 거의 놀 때는 윈도우가
# 일부러 낮춘다. 게임은 코어 몇 개만 바쁘게 해서 전체 사용률로 재면 못 잡는다.
BUSY_CORES_FOR_LIMIT = 2.0


class Clock:
    def __init__(self, min_gap=1.0):
        self.min_gap = min_gap
        self.lock = threading.Lock()
        self.at = 0.0
        self.last = None
        self.query = None

    def _open(self):
        import win32pdh
        q = win32pdh.OpenQuery()
        cs = {n: win32pdh.AddEnglishCounter(q, p)
              for n, p in (("perf", PERF), ("util", UTIL), ("base", BASE))}
        win32pdh.CollectQueryData(q)        # 비율 카운터는 두 번째 수집부터 값이 있다
        self.query = (q, cs)

    def read(self):
        """{"ghz", "busy", "base_ghz", "limited"} 또는 못 읽으면 None.

        여러 곳에서 불러도 min_gap 안에서는 지난 값을 준다. 수집 간격이 너무
        짧으면 비율 카운터가 흔들린다.
        """
        with self.lock:
            now = time.time()
            if now - self.at < self.min_gap:
                return self.last
            self.at = now
            try:
                if self.query is None:
                    self._open()
                    return self.last
                import win32pdh
                q, cs = self.query
                win32pdh.CollectQueryData(q)
                arr = {n: win32pdh.GetFormattedCounterArray(c, win32pdh.PDH_FMT_DOUBLE)
                       for n, c in cs.items()}
            except Exception:
                self.query = None
                self.last = None
                return None
            work = weight = 0.0
            cores = 0
            base = 0.0
            for name, perf in arr["perf"].items():
                if "_Total" in name or perf <= 0:
                    continue
                cores += 1
                mhz = arr["base"].get(name, 0.0)
                base = max(base, mhz)
                busy = min(1.0, arr["util"].get(name, 0.0) / perf)
                work += busy * mhz * perf / 100
                weight += busy
            if not cores or not base:
                self.last = None
                return None
            busy = weight / cores
            if weight <= 0:
                ghz = None
            else:
                ghz = round(work / weight / 1000, 2)
            self.last = {
                "ghz": ghz,
                "busy": round(busy * 100),
                "base_ghz": round(base / 1000, 2),
                "limited": bool(ghz and weight >= BUSY_CORES_FOR_LIMIT and ghz < base / 1000),
            }
            return self.last


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class Gpu:
    """글카 이름·온도·사용률을 드라이버의 nvml.dll 에서 바로 읽는다.

    예전에는 2초마다 nvidia-smi 를 띄웠다. 라디에이터 팬이 글카 온도를 따르게
    되면서 화면을 안 봐도 늘 읽어야 해서, 프로세스를 계속 띄우는 대신 이것으로
    바꿨다(한 번 읽는 데 1ms 도 안 걸린다).
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.nv = None
        self.handle = None
        self.name = ""

    def _open(self):
        nv = ctypes.WinDLL("nvml.dll")
        if nv.nvmlInit_v2() != 0:
            raise OSError("nvmlInit 실패")
        h = ctypes.c_void_p()
        if nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
            raise OSError("글카를 못 찾음")
        buf = ctypes.create_string_buffer(96)
        nv.nvmlDeviceGetName(h, buf, 96)
        self.nv, self.handle = nv, h
        self.name = buf.value.decode(errors="replace")

    def read(self):
        """{"name", "temp", "util"} 또는 못 읽으면 None."""
        with self.lock:
            try:
                if self.nv is None:
                    self._open()
                t = ctypes.c_uint()
                u = _Utilization()
                if (self.nv.nvmlDeviceGetTemperature(self.handle, 0, ctypes.byref(t))
                        or self.nv.nvmlDeviceGetUtilizationRates(self.handle, ctypes.byref(u))):
                    raise OSError("nvml 읽기 실패")
            except Exception:
                # 드라이버를 새로 깔면 핸들이 죽는다. 다음에 처음부터 다시 연다.
                self.nv = None
                return None
            return {"name": self.name, "temp": int(t.value), "util": int(u.gpu)}
