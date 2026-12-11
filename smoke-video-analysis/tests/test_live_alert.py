import pytest

from src.live_alert import AlertGate

def gate():
    '''
        쿨다운 없는 기본 기준: 10초 이상 + 최대 면적 1% 이상
    '''
    return AlertGate(min_duration_s = 10.0, min_max_area_pct = 1.0, cooldown_min = 0)

def frames(g, n, t_from, t_to, area, conf = 0.5, dt = 0.5):
    '''
        t_from부터 t_to까지 0.5초마다 같은 면적의 프레임을 넣고, 판정 결과가 나온 것만 모음
    '''
    out = []
    t = t_from
    while t <= t_to + 1e-9:
        r = g.update(n, t, area, conf)
        if r is not None:
            out.append(r)
        t += dt
    return out

# 9.5초까지만 이어진 연기는 면적이 커도 경고 없음
def test_too_short():
    g = gate()
    g.start(1, 0.0, 5.0, 0.6)                   # 시작 0초, 확정 순간 면적 5%
    assert frames(g, 1, 1.5, 9.5, 5.0) == []

# 오래 이어져도 최대 면적이 1% 미만이면 경고 없음
def test_too_small():
    g = gate()
    g.start(1, 0.0, 0.5, 0.6)
    assert frames(g, 1, 1.5, 12.0, 0.8) == []

# 경계: 정확히 10초, 정확히 1%면 경고 (이상)
def test_boundary():
    g = gate()
    g.start(1, 0.0, 1.0, 0.6)
    out = frames(g, 1, 1.5, 10.0, 1.0)
    assert len(out) == 1
    r = out[0]
    assert r["start"] == 0.0 and r["t"] == 10.0 and r["duration"] == 10.0
    assert r["max_area"] == 1.0 and r["suppressed"] == 0

# 한 이벤트에서 경고는 한 번: 조건을 넘은 뒤 프레임이 더 와도 다시 안 냄
def test_once_per_event():
    g = gate()
    g.start(1, 0.0, 2.0, 0.6)
    out = frames(g, 1, 1.5, 30.0, 3.0)
    assert len(out) == 1 and out[0]["t"] == 10.0

# 최대 면적은 확정 순간 면적부터 셈: 뒤 프레임이 작아도 확정 때 3%면 통과
def test_max_area_from_confirm():
    g = gate()
    g.start(1, 0.0, 3.0, 0.7)
    out = frames(g, 1, 1.5, 10.0, 0.5, conf = 0.4)
    assert len(out) == 1 and out[0]["max_area"] == 3.0
    assert out[0]["conf_max"] == 0.7            # 최고 신뢰도도 확정 순간부터

# 중간에 면적이 커지면 그 순간부터 조건을 봄 (지속은 이미 10초를 넘었어도 면적이 늦게 넘으면 그때 경고)
def test_area_grows_late():
    g = gate()
    g.start(1, 0.0, 0.2, 0.5)
    assert frames(g, 1, 1.5, 14.5, 0.5) == []
    r = g.update(1, 15.0, 1.5, 0.8)
    assert r is not None and r["t"] == 15.0 and r["duration"] == 15.0 and r["max_area"] == 1.5

# 종료하면 상태가 지워지고, 모르는 이벤트 번호의 프레임은 무시
def test_end_and_unknown():
    g = gate()
    g.start(1, 0.0, 2.0, 0.6)
    g.end(1)
    assert g.update(1, 20.0, 5.0, 0.9) is None  # 끝난 이벤트
    assert g.update(9, 20.0, 5.0, 0.9) is None  # 시작한 적 없는 이벤트
    g.end(9)                                    # 모르는 번호를 끝내도 오류 없음

# 이벤트 둘이 따로 셈 (번호가 다르면 서로 영향 없음)
def test_two_events():
    g = gate()
    g.start(1, 0.0, 2.0, 0.6)
    g.end(1)
    g.start(2, 100.0, 2.0, 0.6)
    out = frames(g, 2, 101.5, 110.0, 2.0)
    assert len(out) == 1 and out[0]["start"] == 100.0 and out[0]["duration"] == 10.0

def gate_cd(cooldown_min = 10):
    '''
        쿨다운 있는 기준: 10초 이상 + 1% 이상, 쿨다운 10분
    '''
    return AlertGate(min_duration_s = 10.0, min_max_area_pct = 1.0, cooldown_min = cooldown_min)

def big_event(g, n, t0):
    '''
        t0에 시작해 15초 동안 면적 2%인 이벤트 하나 -> 경고 판정 결과 목록 (보낸 것만)
    '''
    g.start(n, t0, 2.0, 0.6)
    out = frames(g, n, t0 + 1.5, t0 + 15.0, 2.0)
    g.end(n)
    return out

# 10분 안에 경고 조건을 넘는 이벤트 3번 -> 첫 번째만 보냄
def test_cooldown_suppresses():
    g = gate_cd()
    assert len(big_event(g, 1, 0.0)) == 1                  # 경고 시각 10초
    assert big_event(g, 2, 100.0) == []                     # 110초: 쿨다운 안
    assert big_event(g, 3, 300.0) == []                     # 310초: 쿨다운 안

# 쿨다운이 끝난 뒤 첫 경고는 보내고, 그동안 센 건수를 싣고 0으로 돌림
def test_cooldown_counts_then_resets():
    g = gate_cd()
    big_event(g, 1, 0.0)                                    # 보냄 (10초)
    big_event(g, 2, 100.0)                                  # 셈
    big_event(g, 3, 300.0)                                  # 셈
    out = big_event(g, 4, 700.0)                            # 710초: 마지막 보냄(10초)에서 700초 지남
    assert len(out) == 1 and out[0]["suppressed"] == 2
    out = big_event(g, 5, 1400.0)                           # 1410초: 다시 쿨다운 밖
    assert len(out) == 1 and out[0]["suppressed"] == 0      # 0으로 돌아감

# 경계: 마지막 보낸 경고에서 정확히 600초 뒤면 보냄
def test_cooldown_boundary():
    g = gate_cd()
    big_event(g, 1, 0.0)                                    # 경고 10초
    assert big_event(g, 2, 599.0) == []                     # 609초 -> 599초 지남, 셈
    out = big_event(g, 3, 600.0)                            # 610초 -> 정확히 600초 지남
    assert len(out) == 1 and out[0]["suppressed"] == 1

# 쿨다운 기준은 "마지막으로 보낸" 경고 시각: 센 경고가 쿨다운을 늘리지 않음
def test_cooldown_from_last_sent():
    g = gate_cd()
    big_event(g, 1, 0.0)                                    # 보냄 10초
    big_event(g, 2, 500.0)                                  # 셈 510초
    out = big_event(g, 3, 600.0)                            # 610초: 보낸 10초 기준으로 600초 -> 보냄
    assert len(out) == 1

# cooldown_min = 0이면 쿨다운 없음
def test_cooldown_zero():
    g = gate_cd(0)
    assert len(big_event(g, 1, 0.0)) == 1
    out = big_event(g, 2, 20.0)
    assert len(out) == 1 and out[0]["suppressed"] == 0

# 카메라마다 AlertGate가 따로라서 서로 영향 없음
def test_cooldown_per_camera():
    cam_a, cam_b = gate_cd(), gate_cd()
    big_event(cam_a, 1, 0.0)
    assert len(big_event(cam_b, 1, 30.0)) == 1              # 카메라 A가 쿨다운 중이어도 B는 보냄
    assert big_event(cam_a, 2, 60.0) == []

# 조건을 넘는 순간 그 프레임에 연기가 안 보이면(이벤트 끊김 허용 구간) 기다렸다가 연기가 보이는 프레임에서 판정
def test_alert_waits_for_visible_frame():
    g = AlertGate(min_duration_s = 10.0, min_max_area_pct = 1.0)
    g.start(1, 0.0, 2.0, 0.6)
    assert g.update(1, 10.0, 0.0, None) is None          # 10초지만 이 프레임엔 연기 없음
    assert g.update(1, 10.5, None, None) is None         # 면적 정보도 없음
    hit = g.update(1, 11.0, 1.5, 0.5)                    # 연기가 다시 보임 -> 여기서 판정
    assert hit is not None and hit["t"] == 11.0 and hit["duration"] == 11.0

# 미루는 동안 이벤트가 끝나면 경고 없음, 쿨다운 개수도 늘지 않음
def test_alert_never_visible_again():
    g = AlertGate(min_duration_s = 10.0, min_max_area_pct = 1.0, cooldown_min = 10)
    g.start(1, 0.0, 2.0, 0.6)
    assert g.update(1, 10.0, 0.0, None) is None
    g.end(1)
    assert g.suppressed == 0 and g.last_sent is None