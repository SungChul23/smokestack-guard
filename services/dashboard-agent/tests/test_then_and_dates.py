"""2026-12-03: 이어 보기(then), 상대 날짜(요일·앞날 막기), 연결 요약의 법령 범위·시간 상한, 경과 요약 줄."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.tools.core import PeriodError, resolve_period
from tests.test_chat import FakeBedrock, run, say, use

RANK1 = {"scope": "national", "period": "yesterday", "pollutant": "nox", "top_n": 1}


def stages(out):
    return {s["stage"]: s["detail"] for s in out["trace"]["steps"]}


# ── 이어 보기 ──────────────────────────────────────────────────
def test_then_runs_the_next_tool_on_the_picked_row(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_COMPOSE", "0")
    bd = FakeBedrock(use(("rank", {**RANK1, "then": {"tool": "trend"}})))
    out = run(pgdb, bd, "어제 NOx 제일 높은 곳의 추이")
    assert len(bd.calls) == 1  # 모델을 다시 부르지 않는다
    assert out["results"][0]["tool"] == "rank_stacks" and len(out["results"]) == 2
    assert "가나에너지(주) 굴뚝 1" in stages(out)["이어 보기: trend"]  # 어제 1위(60 ppm)
    assert "then" not in out["plan"]["args"]  # 화면에 돌려주는 실행 계획(카드)에는 넣지 않는다
    assert "1시간 평균 추이" in out["text"] or "추이" in out["text"]


def test_then_picks_the_nth_row_and_carries_period(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_COMPOSE", "0")
    out = run(pgdb, FakeBedrock(use(("rank", {**RANK1, "top_n": 5, "then": {"tool": "value", "pick": 2, "period": "yesterday", "measure": "max"}}))), "2위 굴뚝 어제 최댓값")
    assert "가나에너지(주) 굴뚝 2" in stages(out)["이어 보기: value"]


def test_then_is_skipped_when_the_list_has_no_such_row(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_COMPOSE", "0")
    from app.chat import CHAIN_FAIL

    out = run(pgdb, FakeBedrock(use(("rank", {**RANK1, "then": {"tool": "trend", "pick": 3}}))), "3위 추이")
    assert out["results"] == [] and out["status"] == "apology" and out["text"] == CHAIN_FAIL  # 연계가 끊기면 앞 결과(순위)도 빼고 사과 한 번(12-06)


def test_then_on_a_tool_that_cannot_chain_is_rejected_with_an_apology(pgdb):
    bd = FakeBedrock(use(("value", {"scope": "stack_named", "name": "가나에너지 1번", "then": {"tool": "trend"}})), use(("value", {"scope": "stack_named", "name": "가나에너지 1번"})))
    out = run(pgdb, bd, "가나에너지 1번 값")
    assert len(bd.calls) == 1 and out["status"] == "apology"
    assert any(s["stage"] == "호출 검사" and "then" in s["detail"] for s in out["trace"]["steps"])


def test_then_result_is_shown_without_a_summary_on_top(pgdb):
    """맨 위 연결 요약은 쓰지 않는다(12-05: 쓸데없는 요약). 두 결과를 이어 보이고 모델은 한 번만 부른다."""
    bd = FakeBedrock(use(("rank", {**RANK1, "then": {"tool": "margin"}})), say("짧음"))
    out = run(pgdb, bd, "어제 1위 굴뚝 기준까지 여유")
    assert len(bd.calls) == 1 and "lead" not in out and len(out["results"]) == 2 and not out["text"].startswith("질문하신")
    assert "Bedrock 1회" in stages(out)["요약"]


# ── 상대 날짜 ──────────────────────────────────────────────────
def test_context_shows_the_weekday_for_relative_dates(pgdb):
    bd = FakeBedrock(say("끝"))
    run(pgdb, bd, "그저께 값")
    assert "[현재 시각] 2026-11-12(목) 11:40" in bd.calls[0]["messages"][0]["content"][0]["text"]


def test_context_gives_a_date_table_so_the_model_does_not_count_weekdays(pgdb):
    bd = FakeBedrock(say("끝"))
    run(pgdb, bd, "지난주 화요일 값")
    text = bd.calls[0]["messages"][0]["content"][0]["text"]
    assert "[날짜표] 오늘 2026-11-12(목) · 어제 2026-11-11(수) · 그저께 2026-11-10(화)" in text
    assert "이번 주(월~오늘): 2026-11-09(월) 2026-11-10(화) 2026-11-11(수) 2026-11-12(목)" in text
    assert "지난주(월~일): 2026-11-02(월) 2026-11-03(화)" in text and "2026-11-08(일)" in text


def test_date_table_on_a_monday_has_only_today_in_this_week():
    from app.tools.core import date_table

    tbl = date_table(datetime(2026, 11, 23, 9, 0))
    assert "이번 주(월~오늘): 2026-11-23(월)\n" in tbl and "지난주(월~일): 2026-11-16(월)" in tbl and "2026-11-22(일)\n  지지난주(월~일): 2026-11-09(월)" in tbl and tbl.endswith("2026-11-15(일)")


def test_future_or_malformed_date_is_refused():
    now = datetime(2026, 11, 12, 11, 40)
    with pytest.raises(PeriodError, match="아직 오지 않은"):
        resolve_period("date", now, None, "2026-11-13")
    with pytest.raises(PeriodError, match="YYYY-MM-DD"):
        resolve_period("date", now, None, "11월 3일")
    assert resolve_period("date", now, None, "2026-11-03").label == "2026-11-03(화) 하루"


# ── 질의 기록: 이 질문의 Bedrock 호출 전부(purpose) ─────────────
def test_ledger_lists_every_bedrock_call_by_purpose(pgdb):
    from tests.test_chat import FakeGuardrail

    two = use(("value", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox"}), ("value", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "sox"}))
    out = run(pgdb, FakeBedrock(two), "NOx랑 SOx", guardrail=FakeGuardrail())
    purposes = [c["purpose"] for c in out["_ledger"]["calls"]]
    assert purposes == ["tool_choice", "guardrail_input"]  # 연결 요약 호출은 없다(12-05). 코드 문장이라 출력 가드레일도 건너뛴다
    assert out["_ledger"]["tokens"]["in"] == 100


def test_law_usage_counts_retrieve_summary_and_guardrail():
    from app.chat import bedrock_usage

    law = {"tool": "search_law", "summary": {"retrieved": True, "status": "ok", "model": "m", "tokens_in": 900, "tokens_out": 80, "guarded": True}}
    fixed = {"tool": "search_law", "summary": {"fixed": True, "status": "ok", "model": None}}  # 고정 답: 호출 없음
    calls, tin, tout = bedrock_usage([law, fixed, {"tool": "rank_stacks", "summary": {}}])
    assert [c["purpose"] for c in calls] == ["kb_retrieve", "law_summary", "guardrail_output"] and (tin, tout) == (900, 80)
