"""연결 요약(compose.py): 여러 결과가 모두 정상일 때만 모델이 맨 위 1~3문장을 쓰고, 코드가 결과 밖 내용을 막는다(spec 321 FR-1 예외)."""

from __future__ import annotations

from datetime import datetime

import pytest

from app import compose as cp
from app.conversation_store import _result_text, summarize_answer
from app.tools.core import ToolResult, col
from tests.test_chat import FakeBedrock, run, say, use

G1 = {"scope": "stack_named", "name": "가나에너지 1번", "period": "latest"}
TWO = use(("value", {**G1, "pollutant": "nox"}), ("value", {**G1, "pollutant": "sox"}))
GOOD = "가나에너지(주) 굴뚝 1의 가장 최근 정상 값은 NOx 20.00 ppm, SOx 5.00 ppm이며 둘 다 기준을 넘지 않았습니다."


def _res(tool="value", status="ok", **kw) -> ToolResult:
    return ToolResult(tool, status, title=kw.pop("title", "가나에너지(주) 굴뚝 1"), **kw)


# ── 언제 쓰나 ──────────────────────────────────────────────────
def test_only_two_or_more_results_all_ok():
    assert cp.eligible([_res(), _res()])
    assert not cp.eligible([_res()])
    assert not cp.eligible([_res(), _res(status="empty")])
    law_unverified = _res("search_law", summary={"status": "unverified", "text": "…"})
    assert not cp.eligible([_res(), law_unverified])  # 법령 요약이 확인을 못 넘었으면 잇지 않는다


# ── 검사기 ────────────────────────────────────────────────────
SRC_TEXT = "가나에너지(주) 굴뚝 1\nNOx의 2026-11-11 하루 최댓값은 60.00 ppm입니다.\n자료에 실린 지정 기준 50.00 ppm의 120.0%이며 기준을 넘었습니다.\n2026-11-12 11:30 측정분 기준입니다.\n가동개시는 8시간 전까지 통지해야 합니다."
SRC_ROWS = "1) 굴뚝: 가나에너지(주) 굴뚝 1 | 최대값: 60.0 | 넘은 칸 수: 2 | 처음: 2026-11-11 12:30"
Q = "가나에너지 1번 어제 초과했어? 초과면 보고해야 해?"
OK_LEAD = "가나에너지(주) 굴뚝 1의 NOx 2026-11-11 하루 최댓값은 60.00 ppm으로 기준 50.00 ppm의 120.0%를 넘었습니다. 보고 의무 여부는 아래 조문과 관할 기관에서 확인하세요."


def check(lead: str) -> list[str]:
    return cp.verify(lead, Q, SRC_TEXT, SRC_ROWS, ["가나에너지(주)", "다라화학㈜"])


def test_lead_within_results_passes():
    assert check(OK_LEAD) == []


@pytest.mark.parametrize(
    "bad, why",
    [
        (OK_LEAD.replace("굴뚝 1", "굴뚝 8"), "굴뚝 번호"),  # 8은 '8시간'에 있지만 굴뚝 번호로는 없다
        (OK_LEAD.replace("60.00 ppm", "67.00 ppm"), "값"),
        (OK_LEAD.replace("120.0%", "12%"), "값"),  # 12는 날짜에 있지만 %로는 없다
        (OK_LEAD.replace("2026-11-11", "2026-11-09"), "날짜"),
        (OK_LEAD.replace("가나에너지(주)", "다라화학㈜"), "이름"),
        (OK_LEAD + " 따라서 이 굴뚝은 위반에 해당합니다.", "법적 단정"),
        (OK_LEAD.replace("넘었습니다", "넘었다고 나옵니다"), "말투"),
        ("끝", "짧음"),
        ("- " + OK_LEAD, "목록"),
    ],
)
def test_lead_outside_results_is_rejected(bad, why):
    errs = check(bad)
    assert errs and any(why in e for e in errs), errs


def test_count_units_are_not_passed_by_table_values():
    assert any("10곳" in e for e in cp.verify("상위 10곳입니다. 아래 표에서 확인하세요 그대로입니다.", "상위 3곳", "3곳입니다.", "1) 최댓값: 10.0", []))


def test_template_names_each_part():
    t = cp.template([_res(title="가나에너지(주) 굴뚝 1"), _res("search_law", title="초과하면 바로 보고해야 하나")])
    assert t.startswith("질문하신 2가지를") and "① 가나에너지(주) 굴뚝 1" in t and "② 초과하면 바로 보고해야 하나" in t


# ── 재료 ──────────────────────────────────────────────────────
def test_rows_carry_units_and_trend_keeps_first_highest_last():
    t0 = datetime(2026, 11, 11, 10, 0)
    rows = [{"t": t0.replace(hour=10 + i), "value": v, "ratio_pct": v * 2} for i, v in enumerate([10.0, 40.0, 20.0, 15.0])]
    r = ToolResult("trend", "ok", title="가나에너지(주) 굴뚝 1 NOx 1시간 평균 추이", columns=[col("t", "시각"), col("value", "값", "ppm"), col("ratio_pct", "기준 대비", "%")], rows=rows, summary={"n_points": 4})
    txt = cp.rows_text(r)
    assert txt.splitlines()[0].startswith("처음) 시각: 2026-11-11 10:00 | 값: 10.0 ppm | 기준 대비: 20.0%")
    assert "가장 높은 점) 시각: 2026-11-11 11:00 | 값: 40.0 ppm" in txt and "마지막) 시각: 2026-11-11 13:00" in txt and "(전체 4점" in txt
    assert "1시간 평균" in cp.material("추이", [r, r])[0]  # 표 제목이 재료에 들어가 값의 종류(1시간 평균)를 밝힌다


def test_law_quote_table_is_not_material():
    law = _res("search_law", columns=[col("n", "번호"), col("excerpt", "원문 인용")], rows=[{"n": 1, "excerpt": "원문"}], summary={"text": "요약", "status": "ok"})
    assert cp.rows_text(law) == ""


# ── 흐름에 붙기(시험 DB) ───────────────────────────────────────
def test_two_ok_results_get_a_checked_lead_on_top(pgdb):
    bd = FakeBedrock(TWO, say(GOOD))
    out = run(pgdb, bd, "가나에너지 1번 NOx랑 SOx 지금 값")
    assert len(bd.calls) == 2 and "toolConfig" not in bd.calls[1]  # 요약 호출에는 도구 목록을 주지 않는다
    assert out["status"] == "ok" and out["text"].startswith(GOOD) and out["lead"]["by"] == "model"
    assert "NOx" in out["text"].split("\n\n", 1)[1]  # 아래에 결과 문장이 그대로 있다
    step = next(s for s in out["trace"]["steps"] if s["stage"] == "연결 요약")
    assert "검사 통과" in step["detail"]


def test_lead_with_made_up_number_falls_back_to_template(pgdb):
    out = run(pgdb, FakeBedrock(TWO, say(GOOD.replace("20.00 ppm", "27.00 ppm"))), "가나에너지 1번 NOx랑 SOx 지금 값")
    assert out["lead"]["by"] == "template" and out["text"].startswith("질문하신 2가지를") and "27.00" not in out["text"]
    assert "검사 실패" in next(s for s in out["trace"]["steps"] if s["stage"] == "연결 요약")["detail"]


def test_model_failure_falls_back_to_template(pgdb):
    class Boom(FakeBedrock):
        def converse(self, **kw):
            if len(self.calls) == 1:
                self.calls.append(kw)
                raise TimeoutError("read timeout")
            return super().converse(**kw)

    out = run(pgdb, Boom(TWO), "가나에너지 1번 NOx랑 SOx 지금 값")
    assert out["status"] == "ok" and out["lead"]["by"] == "template"


def test_switch_off_uses_template_without_a_model_call(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_COMPOSE", "0")
    bd = FakeBedrock(TWO)
    out = run(pgdb, bd, "가나에너지 1번 NOx랑 SOx 지금 값")
    assert len(bd.calls) == 1 and out["text"].startswith("질문하신 2가지를")


def test_single_result_has_no_lead(pgdb):
    bd = FakeBedrock(use(("value", {**G1, "pollutant": "nox"})))
    out = run(pgdb, bd, "가나에너지 1번 지금 값")
    assert len(bd.calls) == 1 and "lead" not in out


# ── 대화 기록(spec 323): 여러 결과를 모두 남긴다 ─────────────────
def test_conversation_record_keeps_every_part(pgdb):
    out = run(pgdb, FakeBedrock(TWO, say(GOOD)), "가나에너지 1번 NOx랑 SOx 지금 값")
    ev = summarize_answer(out)
    assert [p["tool"] for p in ev["parts"]] == ["stack_value", "stack_value"] and ev["lead"] == GOOD
    text = _result_text(ev)
    assert "(1) [ok] stack_value" in text and "(2) [ok] stack_value" in text


def test_probability_and_ratio_are_not_swapped():
    """AI 판정의 진입 확률과 기준 대비 비율은 둘 다 %다. 확률만 있는 숫자는 '확률'과 함께, 비율 숫자를 확률이라 부르지 않는다(spec 325 A4)."""
    from app.compose import verify

    texts = "가나에너지(주) 굴뚝 1 · NOx: 경고 — 지금 비율이 기준의 80% 이상. 지금 비율 83%(실측) · 60분 안 진입 확률 64%(모델 추정)"
    rows = "60분 안 진입 확률(모델 추정): 64%\n지금 비율(실측): 83.1%"
    ok = verify("가나에너지(주) 굴뚝 1은 경고 단계이고 60분 안 진입 확률은 64%입니다.", "판정", texts, rows)
    assert not [e for e in ok if "확률" in e]
    assert any("확률이라고 밝히지 않음" in e for e in verify("가나에너지(주) 굴뚝 1은 기준의 64% 수준입니다.", "판정", texts, rows))
    assert any("확률처럼" in e for e in verify("가나에너지(주) 굴뚝 1의 진입 확률은 83%입니다.", "판정", texts, rows))
