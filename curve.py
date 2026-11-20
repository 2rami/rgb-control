"""온도 -> 세기 곡선. 펌프와 라디에이터 팬이 같이 쓴다.

곡선은 (온도, 세기%) 점 몇 개이고 사이는 직선으로 잇는다. 대시보드에서
점을 끌어 고치므로, 받은 곡선은 늘 clean() 을 거친 뒤에 쓴다.
"""

MIN_POINTS = 2
MAX_POINTS = 8
TEMP_MIN = 15.0
TEMP_MAX = 95.0


def at(curve, x):
    """곡선 위의 값 하나. 양 끝을 벗어나면 끝값으로 잡는다."""
    if x <= curve[0][0]:
        return curve[0][1]
    if x >= curve[-1][0]:
        return curve[-1][1]
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x0 <= x <= x1:
            t = (x - x0) / (x1 - x0) if x1 != x0 else 0
            return y0 + (y1 - y0) * t
    return curve[-1][1]


def clean(points, floor=0, ceil=100):
    """받은 점들을 쓸 수 있는 곡선으로 만든다. 모양이 아니면 None.

    ★세기는 온도가 오를수록 줄지 않게 편다. 점을 끌다 실수로 뒤가 낮아지면
    더 뜨거운데 덜 식히는 구간이 생긴다 - 화면에서는 그럴듯해 보여도
    냉각에서는 거꾸로 가는 것이다.
    """
    if not isinstance(points, (list, tuple)):
        return None
    if not MIN_POINTS <= len(points) <= MAX_POINTS:
        return None
    out = []
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            return None
        try:
            t, d = float(p[0]), float(p[1])
        except (TypeError, ValueError):
            return None
        if t != t or d != d:            # NaN 은 비교가 다 거짓이라 따로 걸러낸다
            return None
        out.append([round(max(TEMP_MIN, min(TEMP_MAX, t)), 1),
                    int(round(max(floor, min(ceil, d))))])
    out.sort(key=lambda p: p[0])
    for a, b in zip(out, out[1:]):
        if b[0] - a[0] < 1.0:
            return None
        b[1] = max(b[1], a[1])
    return out
