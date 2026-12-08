"""오케스트레이션(spec 326): 고정 계획·Supervisor·분야 Agent·디스패처 풀기·넘기기·한 번 더 고르기·기록. 모델은 가짜(분야별 응답 대기열)."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from app.chat import AskInput, ask
from app.orch.graph import normalize
from app.orch.prompts import AGENTS, R_SUP, size_report
from app.orch.route import code_route, fixed_plan
from app.prompt import SYSTEM
from app.tools.core import PsycopgDb
from app.tools.llm_schema import build_tools
from tests.conftest import NOW

BASE = len(SYSTEM) + len(json.dumps(build_tools(), ensure_ascii=False))


def _resp(parts):
    return {"output": {"message": {"content": parts}}, "usage": {"inputTokens": 50, "outputTokens": 5}}


def q(tool, i=0, **args):
    return {"toolUse": {"toolUseId": f"{tool}{i}", "name": "q", "input": {"tool": tool, **args}}}


def tu(name, i=0, **args):
    return {"toolUse": {"toolUseId": f"{name}{i}", "name": name, "input": args}}


class OrchBedrock:
    """시스템 프롬프트로 어느 Agent인지 알아보고 그 대기열에서 답한다."""

    def __init__(self, **queues):
        self.q = {k: (v if isinstance(v, Exception) else list(v)) for k, v in queues.items()}
        self.calls = []

    def _who(self, system: str) -> str:
        if system == R_SUP:
            return "route"
        for name, (rules, _) in AGENTS.items():
            if system == rules:
                return name
        return "legacy" if "toolConfig" in self.kw_last else "compose"  # 도구 없는 호출은 연결 요약

    def converse(self, **kw):
        self.kw_last = kw
        who = self._who(kw["system"][0]["text"])
        self.calls.append((who, kw))
        if isinstance(self.q.get(who), Exception):
            raise self.q[who]
        items = self.q.get(who) or []
        return _resp(items.pop(0)) if items else _resp([{"text": "끝"}])


@pytest.fixture()
def orch_on(monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")
    monkeypatch.setenv("AGENT_SPLIT", "1")  # 이 파일의 시험은 분야를 나누는 경로(Supervisor·넘김·동시 호출)를 본다. 하나짜리는 test_single_agent


def who(bd):
    return [w for w, _ in bd.calls if w != "compose"]


def run(pgdb, bd, message, **kw):
    return ask(AskInput(message=message, sub="test-sub", **kw), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None)


# ── 코드만(DB 없음) ─────────────────────────────────────────
@pytest.mark.parametrize(("question", "prev", "want", "by"), [
    ("측정기 고장 나면 언제까지 신고해야 해?", None, ["law"], "code"),
    # 12-06 측정: 측정값 말 + 규정을 묻는 말투는 코드가 정하지 않는다(모델 분류). 조건 바꾸기·횟수 묻기는 그대로 데이터
    ("30분 평균이 몇 번 넘어야 초과로 쳐?", None, [], ""),
    ("하루에 두 번 넘으면 초과로 인정돼?", None, [], ""),
    ("값이 0이면 미수신으로 간주돼?", None, [], ""),
    ("고려제지 굴뚝 4 이번 달 초과 몇 번이야?", None, ["data"], "code"),
    ("어제 평균 값으로 봐줘", "data", ["data"], "code"),
    ("제일 위험한 곳", None, ["decision"], "code"),
    ("가나에너지 1번 굴뚝 판정 상태", None, ["decision"], "code"),
    ("어제 초과한 굴뚝 목록이랑 초과하면 해야 하는 조치", None, ["law", "data"], "code"),
    ("표준산소농도가 뭔지랑 대왕페이퍼 1번 굴뚝 지금 값", None, ["law", "data"], "code"),
    ("굴뚝 연기 영상 판정", None, ["video", "decision"], "code"),
    ("그럼 SOx는?", "data", ["data"], "follow"),
    ("그럼 SOx는?", None, [], ""),
    ("안녕 반가워요 모키", None, [], ""),
    ("수신 확인 방법 알려줘", None, ["data"], "code"),  # '방법'의 '법'은 법령이 아니다
    ("경고 났을 때 해야 할 일", None, ["law"], "code"),  # 경고가 났을 때의 의무는 법령(판정 조회가 아니다)
    ("대기환경보전법상 측정기 고장 신고 기한", None, ["law"], "code"),
    ("예측값좀 알려줘", None, ["decision"], "code"),  # 12-04 운영: '값' 때문에 판정+데이터로 나뉨
    ("가나에너지 1번 예상치랑 지금 값", None, ["decision", "data"], "code"),  # 진짜 측정값도 물으면 둘 다
    # 12-06 리뷰: 데이터 질문에도 흔한 법령 말('~가 뭐야'·주기·위반)만으로는 법령으로 보내지 않는다
    ("오늘 상태가 뭐야", None, ["data"], "code"),
    ("1위가 뭐야", None, ["data"], "code"),
    ("이번달 위반 굴뚝", None, ["data"], "code"),
    ("수신 주기 보여줘", None, ["data"], "code"),
    ("위반하면 어떻게 돼?", None, ["law"], "code"),  # 데이터 말이 없으면 그대로 법령
    ("TMS가 뭐야", None, ["law"], "code"),
    ("정도검사 주기가 어떻게 돼?", None, ["law"], "code"),
    ("어제 초과한 굴뚝이랑 위반 시 과태료", None, ["law", "data"], "code"),  # 강한 법령 말(과태료)이 있으면 둘 다
    ("초과 기준이 뭐야", None, ["law", "data"], "code"),  # '기준이 뭐야'는 결과가 아니라 규정을 묻는다
    ("배출허용기준 초과하면 바로 법 위반이야?", None, ["law", "data"], "code"),  # '위반이야?'는 법령('위반 굴뚝'만 데이터)
])
def test_code_route_table(question, prev, want, by):
    assert code_route(question, prev) == (want, by)


def test_fixed_plan_only_for_vague_whole_status():
    assert [c["tool"] for c in fixed_plan("지금 괜찮아?")] == ["attention", "attention", "reception"]
    assert fixed_plan("가나에너지 1번 지금 괜찮아?") is None


def test_every_call_is_at_most_about_a_tenth_of_the_single_prompt():
    sizes = size_report()
    assert sizes["supervisor"] < BASE * 0.02 and sizes["law"] < BASE * 0.10  # 12-06: 법령 Agent에 [문서 목록](41개, 약 2.4천 자, 캐시) — 사용자 말과 법령 말이 달라 문서를 고르게 했다
    assert max(sizes["data"], sizes["decision"]) < BASE * 0.19 and sizes["general"] < BASE * 0.28  # research 11 R2: 10~12% → 12-04 운영 보강 13~14% → 12-05 카드 전용 기능 10개 열기 17~19% → 12-06 pass.to(다시 보내기) +1% · 일반 Agent는 하나짜리 기본 경로가 되며 법령 문서 목록(약 2.4천 자)을 더해 약 27%


def test_normalize_fills_scope_and_period_and_form_missing():
    now = datetime(2026, 11, 26, 10, 0)
    assert normalize({"tool": "value", "args": {"name": "가나에너지 1번"}}, now)["args"]["scope"] == "stack_named"
    assert normalize({"tool": "rank", "args": {"region": "경기"}}, now)["args"]["scope"] == "region"
    assert normalize({"tool": "rank", "args": {}}, now)["args"]["scope"] == "national"
    v = normalize({"tool": "value", "args": {"name": "A 1번", "date": "2026-11-17"}}, now)["args"]
    assert v["period"] == "date" and v["date"] == "2026-11-17"
    s = normalize({"tool": "site_view", "args": {"name": "대왕페이퍼", "date": "2026-11-25"}}, now)["args"]  # R3: date 칸이 없는 도구
    assert s.get("period") == "yesterday" and "date" not in s
    assert normalize({"tool": "request_form", "args": {"card": "value"}}, now)["args"]["missing"] == []
    assert "bogus" not in normalize({"tool": "value", "args": {"name": "A 1번", "bogus": 1}}, now)["args"]


# ── 질문 하나 끝까지(시험 DB) ──────────────────────────────────
def test_on_by_default_and_the_off_switch_uses_the_single_prompt(pgdb, monkeypatch):
    from app.orch import enabled, split_mode

    monkeypatch.delenv("AGENT_ORCH", raising=False)
    monkeypatch.delenv("AGENT_SPLIT", raising=False)
    assert enabled() and split_mode()  # 기본: 분야를 나눈다
    monkeypatch.setenv("AGENT_SPLIT", "0")
    assert not split_mode()  # 하나짜리 Agent
    monkeypatch.setenv("AGENT_ORCH", "0")
    bd = OrchBedrock()
    run(pgdb, bd, "어제 NOx 초과한 곳")
    assert who(bd) == ["legacy"]


def test_data_question_goes_to_data_agent_with_one_small_tool(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("limit_status", condition="exceed", period="yesterday")]])
    out = run(pgdb, bd, "어제 NOx 초과한 곳")
    who, kw = bd.calls[0]
    assert who == "data" and [t["toolSpec"]["name"] for t in kw["toolConfig"]["tools"] if "toolSpec" in t] == ["q", "again", "request_form", "cannot", "last_basis", "explain", "pass"]
    assert out["status"] == "ok" and "하루에 기준을 넘은 굴뚝은 1곳(사업장 1곳)입니다" in out["text"]
    assert out["plan"]["card"] == "limit_status" and out["orch"] == {"domains": ["data"], "by": "code", "passed": False, "steps": 1}
    assert [c.get("stage") for c in out["_ledger"]["calls"] if c.get("purpose") == "tool_choice"] == ["data"]


def test_fixed_plan_calls_no_model(pgdb, orch_on):
    bd = OrchBedrock()
    out = run(pgdb, bd, "지금 괜찮아?")
    assert who(bd) == [] and [r["tool"] for r in out["results"]][:1] == ["list_by_condition"] and out["orch"]["by"] == "fixed"


def test_unknown_words_use_the_short_route_call_then_the_agent(pgdb, orch_on):
    bd = OrchBedrock(route=[[tu("route", d=["data"])]], data=[[q("value", name="가나에너지(주) 1번", period="latest")]])
    out = run(pgdb, bd, "가나에너지 거기 좀 봐줘")
    assert who(bd) == ["route", "data"] and out["orch"]["by"] == "model"
    assert len(bd.calls[0][1]["toolConfig"]["tools"]) == 2  # route 하나 + 캐시 표시


def test_route_failure_ends_with_the_model_down_message(pgdb, orch_on):
    """12-06: Supervisor 호출 예외는 일반 Agent로 넘기지 않고(Bedrock 더 안 부름) 짧은 안내로 끝낸다."""
    from app.chat import MODEL_DOWN

    bd = OrchBedrock(route=TimeoutError("read timeout"), general=[[q("limit_status", condition="exceed")]])
    out = run(pgdb, bd, "음 그거 좀")
    assert who(bd) == ["route"] and out["status"] == "unavailable" and out["text"] == MODEL_DOWN


def test_pass_ends_with_the_unclear_sentence_without_the_general_agent(pgdb, orch_on):
    from app.chat import CANNOT_TEXT

    bd = OrchBedrock(law=[[tu("pass")]], general=[[q("limit_status", condition="exceed", period="yesterday")]])
    out = run(pgdb, bd, "규정상 그거 어떻게 해")
    assert who(bd) == ["law"] and out["orch"]["passed"] is True and out["text"] == CANNOT_TEXT["unclear"]


def test_pass_pointing_elsewhere_reroutes_once(pgdb, orch_on):
    """12-06: 잘못 온 Agent가 pass(to=다른 분야)면 그 Agent에게 한 번만 다시 보낸다(Supervisor는 다시 안 부름)."""
    bd = OrchBedrock(law=[[tu("pass", to="data")]], data=[[q("limit_status", condition="exceed", period="yesterday")]])
    out = run(pgdb, bd, "규정상 그거 어떻게 해")
    assert who(bd) == ["law", "data"] and out["orch"]["rerouted"] == "law→data" and out["orch"]["passed"] is False
    assert out["orch"]["domains"] == ["data"] and {r["tool"] for r in out["results"]} >= {"limit_status"}
    assert "다시 보내기" in [s["stage"] for s in out["trace"]["steps"]]


def test_form_for_an_unknown_target_apologizes_but_a_feature_form_does_not(pgdb, orch_on):
    """12-06 결정: 부를 수 있는 도구인데 폼을 열면(대상을 모름) 사과, 모델 도구에 없는 기능 카드 폼은 안내만."""
    from app.chat import FORM_CHOOSE, FORM_SORRY

    out = run(pgdb, OrchBedrock(route=[[tu("route", d=["data"])]], data=[[tu("request_form", card="site_view")]]), "1~10까지의 굴뚝을 보여줘")
    assert out["form"]["message"] == FORM_SORRY and out["text"].startswith("어느 굴뚝·사업장을 볼지") and "죄송" not in out["text"]  # 12-07: 대상만 필요하니 중립 문구
    out2 = run(pgdb, OrchBedrock(route=[[tu("route", d=["data"])]], data=[[tu("request_form", card="report")]]), "보고서 하나 뽑아 줘 봐")
    assert out2["form"]["message"] == FORM_CHOOSE and out2["form"]["missing"] == ["kind", "scope"]  # 12-07: 빈 칸 없는 폼은 고를 칸을 연다


def test_pass_together_with_a_real_call_keeps_the_call(pgdb, orch_on):
    """12-06 측정: 조회 + pass(to=law)를 함께 내면 조회까지 버려 데이터 답이 빠졌다."""
    bd = OrchBedrock(law=[[tu("search_law", query="초과 시 조치")]], data=[[q("limit_status", condition="exceed"), tu("pass", to="law")]])
    out = run(pgdb, bd, "초과하면 뭘 해야 해?")
    assert {r["tool"] for r in out["results"]} >= {"limit_status"} and out["orch"]["passed"] is False


def test_name_put_in_the_find_field_moves_to_the_name_field():
    from app.orch.graph import normalize

    c = normalize({"tool": "site_view", "args": {"query": "포스코", "period": "yesterday"}}, NOW)
    assert c["args"]["name"] == "포스코" and c["args"]["scope"] == "site_named" and "query" not in c["args"]
    assert normalize({"tool": "find", "args": {"query": "포스코"}}, NOW)["args"] == {"query": "포스코"}


def test_a_tool_outside_the_agents_domain_is_dropped_with_a_short_apology(pgdb, orch_on):
    from app.chat import PART_FAIL

    bd = OrchBedrock(route=[[tu("route", d=["data"])]], data=[[q("decision_status", name="가나에너지 굴뚝 1"), q("limit_status", condition="exceed")]])
    out = run(pgdb, bd, "1~10까지의 굴뚝을 보여줘")
    assert [r["tool"] for r in out["results"]] == ["limit_status"] and PART_FAIL in out["text"]
    assert "분야 밖 호출" in [s["stage"] for s in out["trace"]["steps"]]


def test_reroute_happens_only_once_and_never_back(pgdb, orch_on):
    from app.chat import CANNOT_TEXT

    bd = OrchBedrock(law=[[tu("pass", to="data")]], data=[[tu("pass", to="law")]])  # 되돌려 보내기·두 번째 다시 보내기 없음
    out = run(pgdb, bd, "규정상 그거 어떻게 해")
    assert who(bd) == ["law", "data"] and out["orch"]["passed"] is True and out["text"] == CANNOT_TEXT["unclear"]
    bd2 = OrchBedrock(law=[[tu("pass", to="none")]], data=[[q("limit_status", condition="exceed")]])
    out2 = run(pgdb, bd2, "규정상 그거 어떻게 해")
    assert who(bd2) == ["law"] and out2["text"] == CANNOT_TEXT["unclear"]


def test_all_parallel_passes_reroute_to_an_uncalled_domain(pgdb, orch_on):
    bd = OrchBedrock(law=[[tu("pass", to="decision")]], data=[[tu("pass", to="law")]], decision=[[q("forecast", scope="national")]])
    out = run(pgdb, bd, "초과하면 뭘 해야 해?")  # law+data로 감(코드 분류) → 둘 다 넘김 → 안 부른 decision만
    assert sorted(who(bd)) == ["data", "decision", "law"] and out["orch"]["rerouted"].endswith("→decision")
    assert out["orch"]["passed"] is False


def test_mixed_question_runs_both_agents_and_answers_both(pgdb, orch_on):
    bd = OrchBedrock(law=[[tu("search_law", query="배출허용기준 초과 보고")]], data=[[q("limit_status", condition="exceed", period="yesterday")]])
    out = run(pgdb, bd, "어제 초과한 굴뚝 목록이랑 초과하면 해야 하는 조치")
    assert sorted(who(bd)) == ["data", "law"] and out["orch"]["domains"] == ["law", "data"]
    assert {r["tool"] for r in out["results"]} >= {"limit_status"}


def test_find_result_gets_one_more_pick_from_the_same_agent(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("find", query="가나에너지")], [q("site_view", name="가나에너지(주)", period="latest")]])
    out = run(pgdb, bd, "가나에너지 굴뚝들 지금 비교")
    assert who(bd) == ["data", "data"]
    second = bd.calls[1][1]["messages"]
    assert second[-1]["role"] == "user" and "toolResult" in second[-1]["content"][0]  # find 결과를 보고 다시 고름
    assert "한 번 더 고르기" in [s["stage"] for s in out["trace"]["steps"]]


def test_bad_call_is_an_apology_without_sending_it_back(pgdb, orch_on):
    from app.chat import APOLOGY

    bd = OrchBedrock(data=[[q("limit_status", condition="warning")], [q("limit_status", condition="exceed")]])
    out = run(pgdb, bd, "초과한 곳")
    assert who(bd) == ["data"] and out["status"] == "apology" and out["text"] == APOLOGY


def test_video_is_isolated_and_ready_later(pgdb, orch_on):
    bd = OrchBedrock()
    out = run(pgdb, bd, "굴뚝 영상 보여줘")
    assert bd.calls == [] and "준비 중" in out["text"] and out["results"] == []


def test_follow_up_uses_previous_domain(pgdb, orch_on):
    bd = OrchBedrock(decision=[[q("decision_status", name="가나에너지(주) 1번")]])
    run(pgdb, bd, "그럼 SOx는?", prev_domain="decision")
    assert who(bd)[0] == "decision" and set(who(bd)) == {"decision"}  # 결과가 비면 같은 Agent에게 한 번 더 묻는다(지금 경로와 같음)


def test_one_agent_failing_keeps_the_other_result(pgdb, orch_on):
    bd = OrchBedrock(law=RuntimeError("throttled"), data=[[q("limit_status", condition="exceed", period="yesterday")]])
    out = run(pgdb, bd, "어제 초과한 굴뚝 목록이랑 초과하면 해야 하는 조치")
    assert out["status"] == "ok" and out["plan"]["card"] == "limit_status"
    errs = [c for c in out["_ledger"]["calls"] if c.get("error")]
    assert errs and errs[0]["stage"] == "law"


def test_state_keeps_last_domain_and_resume_clears_it():
    from app.conversation_store import next_state, summarize_answer

    ev = summarize_answer({"results": [{"tool": "decision_status", "status": "ok", "rows": []}], "plan": {"card": "decision_status", "args": {}},
                           "orch": {"domains": ["decision"], "by": "code", "passed": False, "steps": 1}})
    assert ev["orch"]["domains"] == ["decision"]
    assert next_state({}, ev, None)["last_domain"] == "decision"


def test_model_text_that_copies_an_agent_rule_is_blocked(pgdb, orch_on):
    from app.orch.prompts import R_DATA

    bd = OrchBedrock(route=[[tu("route", d=["data"])]], data=[[{"text": R_DATA}], [{"text": R_DATA}]])
    out = run(pgdb, bd, "음 그거 좀")
    assert out["status"] in ("refused", "apology") and R_DATA[:30] not in out["text"]  # 모델 글은 보이지 않는다(2026-12-04): 고정 문장


def test_every_agent_must_pick_a_tool_and_only_the_follow_up_may_answer_in_text(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("find", query="가나에너지")], [q("site_view", name="가나에너지(주)", period="latest")]])
    run(pgdb, bd, "가나에너지 굴뚝들 지금 비교")
    choices = [kw["toolConfig"]["toolChoice"] for w, kw in bd.calls if w == "data"]
    assert choices == [{"any": {}}, {"auto": {}}]  # 첫 고르기는 꼭 도구, find 결과를 본 뒤는 글도 된다
    bd2 = OrchBedrock(route=[[tu("route", d=["other"])]], general=[[tu("cannot", why="out_of_scope")]])
    out = run(pgdb, bd2, "음 그거 좀")
    assert [kw["toolConfig"]["toolChoice"] for w, kw in bd2.calls if w == "general"] == [{"any": {}}]  # 2026-12-04: 일반 Agent도 도구·cannot만
    assert out["status"] == "refused" and out["text"].startswith("굴뚝 측정값·AI 판정")


def test_activity_log_has_orch_and_cost_estimate(pgdb, orch_on, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="agent")
    bd = OrchBedrock(data=[[q("limit_status", condition="exceed", period="yesterday")]])
    run(pgdb, bd, "어제 NOx 초과한 곳")
    line = next(json.loads(r.getMessage()) for r in caplog.records if '"agent_ask"' in r.getMessage())
    assert line["orch"]["domains"] == ["data"] and line["orch"]["by"] == "code"
    assert line["cost_usd_est"] == round((50 * 1.0 + 5 * 5.0) / 1_000_000, 6)  # 가짜 모델: 호출 1회 입력 50·출력 5 토큰


def test_normalize_does_not_change_the_tool_the_model_chose():
    """12-05: 코드가 모델의 도구를 바꾸지 않는다(예전: 굴뚝 이름이 있는 forecast → decision_status). 이름 별칭(first_seen)과 '최근 N일'만 옮긴다."""
    now = datetime(2026, 12, 4, 15, 0)
    assert normalize({"tool": "forecast", "args": {"name": "한국지역난방공사 청주지사 굴뚝 4", "pollutant": "nox"}}, now)["tool"] == "forecast"
    first = normalize({"tool": "first_seen", "args": {"name": "사아정유"}}, now)
    assert first["tool"] == "last_ok" and first["args"]["view"] == "first"
    four = normalize({"tool": "value", "args": {"name": "가나에너지 1번", "days": 4, "measure": "max"}}, now)
    assert (four["args"]["date_from"], four["args"]["date_to"]) == ("2026-12-01", "2026-12-04") and "period" not in four["args"]
    assert normalize({"tool": "margin", "args": {"name": "가나에너지 1번", "days": 4}}, now)["args"]["period"] == "week"  # 날짜 범위를 못 받는 도구는 덮는 기간


def test_a_form_from_one_agent_is_dropped_when_another_agent_answers(pgdb, orch_on):
    bd = OrchBedrock(decision=[[q("decision_status", name="가나에너지(주) 1번")]], data=[[tu("request_form", card="forecast", known={"name": "가나에너지(주) 1번"})]])
    out = run(pgdb, bd, "가나에너지 1번 예상치랑 지금 값")
    assert out["form"] is None and out["status"] != "form"
    assert "폼 생략" in [s["stage"] for s in out["trace"]["steps"]]


# ── 12-04 단일 굴뚝 점검에서 나온 것 ─────────────────────────────
def test_free_answer_gets_a_follow_up_card(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("value", name="가나에너지(주) 굴뚝 1", period="latest")]])
    out = run(pgdb, bd, "가나에너지 1번 굴뚝 지금 NOx 값")
    assert out["status"] == "ok" and out["next"] and out["next"]["plan"]["card"] == "trend"


def test_card_plan_for_decision_maps_view_to_the_right_card():
    from app.chat import _card_plan
    from app.tools import catalog as C

    assert _card_plan("decision_status", {"scope": "stack_selected", "target": "S1:1", "view": "cause"})["card"] == "alert_cause"
    p = _card_plan("decision_status", {"scope": "stack_selected", "target": "S1:1", "view": "status"})
    assert p["card"] == "decision" and "view" not in p["args"] and C.prepare(p).status == "ok"


def test_a_quiet_pass_does_not_call_general_when_another_agent_answered(pgdb, orch_on):
    from app.chat import CANNOT_TEXT

    bd = OrchBedrock(law=[[tu("search_law", query="배출허용기준 초과 시 조치")]], data=[[tu("pass")]])
    out = run(pgdb, bd, "초과하면 뭘 해야 해?")
    assert "general" not in who(bd) and out["orch"]["passed"] is False
    bd2 = OrchBedrock(law=[[tu("pass")]], data=[[tu("pass")]], general=[[q("limit_status", condition="exceed")]])
    out2 = run(pgdb, bd2, "초과하면 뭘 해야 해?")
    assert "general" not in who(bd2) and out2["orch"]["passed"] is True and out2["text"] == CANNOT_TEXT["unclear"]


def test_slow_query_is_cut_with_a_friendly_message():
    from app.tools.plan_call import SLOW_QUERY, Ctx, run_tool

    class QueryCanceled(Exception):
        pass

    class SlowDb:
        def query(self, *a, **k):
            raise QueryCanceled("canceling statement due to statement timeout")

    r = run_tool("forecast", {"scope": "national"}, Ctx(SlowDb(), datetime(2026, 12, 4, 15, 0), []))
    assert r.status == "error" and r.notices == [SLOW_QUERY]
