"""재생 중 CPU 깨워 두기: 판단 (올리기·내리기·기다림 늘리기) 과 되돌리기 (소리 멈춤 · 끄기 · 비정상 종료 · 배터리)."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.cpu_floor import Governor, CpuFloor, DOWN_AFTER, BACKOFF_MAX  # noqa: E402


class FakePlan:
    def __init__(self, value=5, scheme="s1"):
        self.values = {scheme: value}
        self.scheme = scheme
        self.battery = False
        self.writes = []

    def active(self):
        return self.scheme

    def read(self, scheme):
        return self.values.get(scheme, 0)

    def write(self, scheme, value):
        self.values[scheme] = value
        self.writes.append((scheme, value))

    def on_battery(self):
        return self.battery


def test_governor_ladder():
    g = Governor(user=5, level=5)
    assert g.tick(0, 30) == 5, "가벼우면 안 건드림"
    assert g.tick(2, 55) == 40 and g.tick(4, 55) == 60, "50 % 넘으면 한 칸씩"
    assert g.tick(6, 85) == 100, "80 % 넘으면 바로 100"
    assert g.tick(8, 45) == 100, "40~50 % 는 그대로"
    t = 10
    g.tick(t, 20)
    assert g.tick(t + DOWN_AFTER - 1, 20) == 100, "30초 전엔 안 내림"
    assert g.tick(t + DOWN_AFTER, 20) == 80, "30초 한가하면 한 칸 내림"
    # 내리자마자 다시 바쁨 → 올리고, 다음엔 두 배 기다림
    assert g.tick(t + DOWN_AFTER + 2, 60) == 100 and g.down_wait == 2 * DOWN_AFTER
    for _ in range(10):
        g._set(80, 0), setattr(g, "last_down", 0), g._set(100, 1)
    assert g.down_wait == BACKOFF_MAX, "최대 8분"
    assert g.tick(1000, None) == 5, "소리가 멈추면 원래 값"


def test_user_value_is_floor():
    g = Governor(user=70, level=70)
    assert g.steps() == [70, 80, 100]
    assert g.tick(0, 55) == 80 and g.tick(2, 90) == 100
    g.tick(3, 10)
    g.tick(3 + DOWN_AFTER, 10)
    g.tick(4 + DOWN_AFTER, 10)
    assert g.tick(4 + 2 * DOWN_AFTER, 10) == 70, "사용자 값 밑으로는 안 내려감"
    assert Governor(user=100, level=100).tick(0, 99) == 100, "이미 100 이면 할 게 없음"


def test_cpu_floor_apply_and_restore():
    d = Path(tempfile.mkdtemp())
    marker = d / "cpu_floor.json"
    plan = FakePlan(value=5)
    cf = CpuFloor(marker, plan)
    assert cf.tick(0, 20) is None and plan.writes == [], "가벼우면 아무것도 안 씀"
    assert cf.tick(2, 60) == 40 and plan.values["s1"] == 40
    assert json.loads(marker.read_text("utf-8")) == {"scheme": "s1", "value": 5}, "올리기 전에 원래 값을 적어 둠"
    assert cf.tick(4, 90) == 100
    assert cf.tick(6, None) is None and plan.values["s1"] == 5 and not marker.exists(), "소리가 멈추면 되돌림"
    # 다시 바빠짐 → 배터리로 바뀜 → 되돌림
    cf.tick(8, 90)
    assert plan.values["s1"] == 100
    plan.battery = True
    assert cf.tick(10, 90) is None and plan.values["s1"] == 5, "배터리일 땐 안 올림"
    plan.battery = False
    # 끄기
    cf.tick(12, 90)
    cf.restore()
    assert plan.values["s1"] == 5 and not marker.exists() and cf.applied is None
    # 사용자가 전원 구성표를 바꿈 → 이전 것 되돌림
    cf.tick(14, 90)
    plan.scheme = "s2"
    assert cf.tick(16, 90) is None and plan.values["s1"] == 5
    assert cf.tick(18, 90) == 100 and plan.values["s2"] == 100
    cf.restore()


def test_recover_after_crash():
    d = Path(tempfile.mkdtemp())
    marker = d / "cpu_floor.json"
    plan = FakePlan(value=5)
    cf = CpuFloor(marker, plan)
    cf.tick(0, 95)
    assert plan.values["s1"] == 100 and marker.exists()
    # 앱이 죽음 (restore 못 부름) → 다음 실행
    cf2 = CpuFloor(marker, plan)
    cf2.recover()
    assert plan.values["s1"] == 5 and not marker.exists(), "다음 실행 때 원래 값으로"
    CpuFloor(marker, plan).recover()   # 표시 파일이 없으면 아무것도 안 함
    assert plan.writes[-1] == ("s1", 5)


def test_real_power_plan_read_only():
    """실제 Windows 에서 읽기만 (쓰지 않음)."""
    import os
    if os.name != "nt":
        return
    from app.core.cpu_floor import PowerPlan
    p = PowerPlan()
    s = p.active()
    v = p.read(s)
    assert len(s) == 36 and 0 <= v <= 100, (s, v)
    assert isinstance(p.on_battery(), bool)


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    print(f"{n} passed")
