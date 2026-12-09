"""측정 자료 도구 하나(data·why·info → 내부 조회, app/tools/semantic.py, 12-09).

설계 tool-redesign-draft.md C절 '검수용 대응 예'의 질문 → 칸 → 내부 도구. 못 하는 조합은 다른 도구로 바꾸지 않고 Unsupported.
"""

from __future__ import annotations

import pytest

from app.tools.semantic import Unsupported, resolve
from tests.test_orch import OrchBedrock, run, tu

DATA_ROUTE = [[tu("route", d=["data"])]]


@pytest.mark.parametrize(("question", "args", "tool", "want"), [
    ("지금 위험한 곳 알려줘", {"metric": "grade", "grade": "위험", "or_above": True}, "limit_status", {"look": "now", "grade": "위험", "or_above": True}),
    ("경고 몇 개야?", {"metric": "grade", "agg": "count", "grade": "경고"}, "limit_status", {"grade": "경고"}),
    ("지역별 단계 현황", {"metric": "grade", "by": "sido"}, "signal", {"group_by": "sido"}),
    ("○○ 사업장 오늘 추세", {"name": "가나에너지", "agg": "series", "period": "today"}, "trend", {"name": "가나에너지", "period": "today"}),
    ("초과 제일 많이 한 곳", {"metric": "exceed", "agg": "count", "top_n": 5}, "limit_status", {"look": "count"}),
    ("가장 오래 초과", {"metric": "exceed", "agg": "longest"}, "limit_status", {"look": "duration"}),
    ("밤사이 새로 넘은 곳", {"metric": "exceed", "agg": "new", "since": "evening"}, "limit_status", {"look": "new", "since": "evening"}),
    ("몇 시에 제일 높았어?", {"name": "가나에너지 1번", "agg": "peak_time"}, "value", {"measure": "peak_time"}),
    ("가나 1번 지금 몇 %야", {"name": "가나에너지 1번", "agg": "latest"}, "value", {"measure": "ratio"}),
    ("가나 1번 지금 ppm", {"name": "가나에너지 1번", "metric": "value", "agg": "latest"}, "value", {"measure": "last"}),
    ("기준까지 얼마나 남았어", {"name": "가나에너지 1번", "agg": "headroom"}, "margin", {}),
    ("어제 가장 높은 굴뚝 5곳", {"agg": "max", "period": "yesterday", "top_n": 5}, "rank", {"measure": "max", "metric": "ratio", "top_n": 5}),
    ("지금 가장 높은 곳", {"agg": "latest"}, "rank", {"period": "latest"}),
    ("가나에너지 굴뚝들 비교", {"name": "가나에너지", "by": "stack", "agg": "mean"}, "site_view", {"measure": "mean"}),
    ("주로 몇 시에 높아", {"name": "가나에너지 1번", "by": "hour_of_day"}, "hour_pattern", {}),
    ("어제보다 오늘 높아?", {"name": "가나에너지 1번", "agg": "mean", "period": "today", "vs": {"period_b": "yesterday"}}, "compare", {"compare_by": "period", "period_a": "today", "period_b": "yesterday"}),
    ("1번이랑 2번 비교", {"name": "가나에너지 1번", "vs": {"name_b": "가나에너지 2번"}}, "compare", {"compare_by": "target", "name_b": "가나에너지 2번"}),
    ("가동중지 많은 곳", {"metric": "empty", "empty_reason": "stopped"}, "empty_cells", {"focus": "stopped"}),
    ("끊긴 곳", {"metric": "empty"}, "empty_cells", {"focus": "empty"}),
    ("가나 1번 마지막 정상 값", {"name": "가나에너지 1번", "metric": "empty", "agg": "latest"}, "last_ok", {}),
    ("최근 6시간 급등", {"metric": "change", "agg": "rise", "hours": 6}, "surge", {"hours": 6}),
    ("80% 넘은 곳", {"at_least": 80}, "limit_status", {"threshold": 80.0, "at_least": True}),
    ("경고 목록에 몇 개야?", {"preset": "alerts"}, "screen", {"show": "alerts"}),
    ("상승 추세 알림", {"preset": "rising_notice"}, "screen", {"show": "rising"}),
    ("가나 1번 어때?", {"name": "가나에너지 1번"}, "stack_summary", {}),
    ("지금 전체 어때?", {}, "limit_status", {"look": "now", "grade": "주의", "or_above": True}),
])
def test_questions_map_to_one_inner_tool(question, args, tool, want):
    got, a = resolve("data", args)
    assert got == tool, question
    assert {k: a.get(k) for k in want} == want, question


@pytest.mark.parametrize(("args", "want"), [
    ({"agg": "series", "scope": "region", "region": "경기"}, {"agg": "series"}),  # 지역 추이(D-1)
    ({"metric": "ratio", "agg": "mean", "by": "sido"}, {"by": "sido"}),  # 지역별 값 집계
    ({"metric": "exceed", "by": "sido"}, {"metric": "exceed", "agg": "count"}),
    ({"metric": "change", "agg": "between"}, {"agg": "between"}),
    ({"pollutant": "both", "agg": "series", "name": "가나에너지 1번"}, {"items": ["nox", "sox"]}),  # NOx·SOx 같이
    ({"pollutant": "dust", "agg": "max", "period": "today"}, {"items": ["tsp"]}),  # 다른 물질(먼지=tsp)
    ({"metric": "empty", "agg": "rate", "by": "site"}, {"metric": "empty", "agg": "rate"}),
])
def test_combinations_old_tools_cannot_do_go_to_the_composer(args, want):
    tool, a = resolve("data", args)
    assert tool == "compose" and {k: a.get(k) for k in want} == want


def test_only_a_missing_comparison_target_is_unsupported():
    with pytest.raises(Unsupported):
        resolve("data", {"vs": {"x": 1}})


def test_why_and_info():
    assert resolve("why", {"name": "가나에너지 1번"})[0] == "why_now"
    assert resolve("why", {"name": "가나에너지 1번", "about": "device"})[0] == "device_suspect"
    assert resolve("info", {"name": "가나에너지"})[0] == "site_info"
    assert resolve("info", {"name": "가나에너지 1번", "about": "first_data"}) == ("last_ok", {"name": "가나에너지 1번", "view": "first"})
    assert resolve("info", {"query": "가나"}) == ("find", {"query": "가나"})


def test_a_data_call_runs_through_to_an_answer(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")
    monkeypatch.setenv("AGENT_SPLIT", "1")
    call = {"toolUse": {"toolUseId": "d0", "name": "data", "input": {"name": "가나에너지(주) 굴뚝 2", "agg": "latest", "pollutant": "nox"}}}
    out = run(pgdb, OrchBedrock(route=DATA_ROUTE, data=[[call]]), "가나에너지 2번 굴뚝 지금 몇 %야")
    assert out["status"] == "ok" and out["results"][0]["tool"] == "stack_value" and "92" in out["text"]
    assert any(s["stage"] == "조회 칸" and "data → value" in s["detail"] for s in out["trace"]["steps"])


def test_a_region_trend_now_runs_through_the_composer(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")
    monkeypatch.setenv("AGENT_SPLIT", "1")
    call = {"toolUse": {"toolUseId": "d0", "name": "data", "input": {"agg": "series", "scope": "region", "region": "경기", "by": "site", "period": "today"}}}
    out = run(pgdb, OrchBedrock(route=DATA_ROUTE, data=[[call]]), "경기도 사업장별 오늘 추이")
    assert out["status"] == "ok" and out["results"][0]["tool"] == "data", out["text"]


def test_new_fields_from_real_questions():
    assert resolve("data", {"name": "가나에너지", "vs": {"same_region": True}})[0] == "region_compare"  # '같은 지역 안에서 어느 정도야'
    t, a = resolve("data", {"metric": "grade", "grade": "주의", "or_above": True, "vs": {"period_b": "yesterday_same_time"}})  # '어제 같은 시각보다 주의 대상이 늘었어?'
    assert t == "compose" and a["period_b"] == "yesterday_same_time"
    t, a = resolve("data", {"metric": "exceed", "agg": "count", "limit_scale": 0.9, "period": "month"})  # '기준이 10% 낮아지면'
    assert t == "compose" and a["limit_scale"] == 0.9
    t, a = resolve("data", {"metric": "exceed", "agg": "count", "by": "day", "period": "this_week"})  # '이번 주 초과한 날이 며칠'
    assert t == "compose" and a["by"] == "day"
