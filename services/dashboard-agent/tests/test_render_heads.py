"""결과 하나뿐인 답의 코드 한 줄(2026-12-04): 순위는 1위, 추이는 가장 높았던 때·마지막 값을 문장으로."""

from __future__ import annotations

from datetime import datetime

from app.tools.core import ToolResult
from app.tools.render import render


def test_rank_head_ppm_with_limit_ratio():
    r = ToolResult("rank_stacks", "ok", "전국 NOx 최댓값 높은 순서",
                   rows=[{"rank": 1, "subject": "가나에너지(주) 굴뚝 3", "score": 48.0, "limit_value": 50.0}, {"rank": 2, "subject": "다라화학 굴뚝 1", "score": 30.0, "limit_value": 50.0}],
                   summary={"measure": "max", "metric": "value", "unit": "ppm"})
    text = render(r)
    assert "1위는 가나에너지(주) 굴뚝 3, 최댓값 48.00 ppm(허용기준의 96.0%)입니다. 모두 2곳입니다." in text


def test_rank_head_ratio_metric_and_missing_limit():
    r = ToolResult("rank_stacks", "ok", "t", rows=[{"subject": "A 굴뚝 1", "score": 91.2, "limit_value": None}], summary={"measure": "mean", "unit": "%"})
    assert "1위는 A 굴뚝 1, 기준 대비 평균 91.2%입니다." in render(r)
    r2 = ToolResult("rank_stacks", "ok", "t", rows=[{"subject": "A 굴뚝 1", "score": 12.0, "limit_value": None}], summary={"measure": "max", "unit": "ppm"})
    assert "1위는 A 굴뚝 1, 최댓값 12.00 ppm입니다." in render(r2)


def test_trend_head_slot_and_average():
    t = [datetime(2026, 12, 4, h, 0) for h in (9, 10, 11)]
    r = ToolResult("trend", "ok", "t", rows=[{"t": t[0], "value": 20.0, "ratio_pct": 40.0}, {"t": t[1], "value": 45.0, "ratio_pct": 90.0}, {"t": t[2], "value": None, "ratio_pct": None}],
                   summary={"grain": "slot", "n_points": 3})
    text = render(r)
    assert "가장 높았던 때는 2026-12-04 10:00의 45.00 ppm(기준의 90.0%), 마지막은 2026-12-04 10:00의 45.00 ppm입니다. 3개 점입니다." in text
    r2 = ToolResult("trend", "ok", "t", rows=[{"t": t[0], "value": 20.0, "ratio_pct": 80.0}], summary={"grain": "hour", "n_points": 1})
    assert "평균이 가장 높았던 때는" in render(r2) and "기준의" not in render(r2).split("입니다.")[0]


def test_trend_all_empty_values_keeps_count_only():
    r = ToolResult("trend", "ok", "t", rows=[{"t": datetime(2026, 12, 4, 9), "value": None}], summary={"grain": "slot", "n_points": 1})
    assert "1개 점입니다." in render(r) and "가장 높았던" not in render(r)
