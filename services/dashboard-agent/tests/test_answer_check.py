"""답의 값이 그 굴뚝·그 물질의 값인지(app/answer_check.py). 실제로 틀린 답의 모양을 가상 이름으로 옮겼다(12-10)."""

from __future__ import annotations

from app.answer_check import misplaced, says_any, uncited_law, unpair, without_law

A, B = "㈜가나에너지 굴뚝 1", "다라화학(주) 진주공장 굴뚝 12"
NOW = {"tool": "now_status", "title": f"{A} 지금 상태", "meta": {}, "rows": [
    {"subject": A, "stack_key": "x|1", "item": "NOx", "value": 208.61, "limit_value": 150.0, "ratio_pct": 139.1, "at": "2026-12-10T09:00"},
    {"subject": A, "stack_key": "x|1", "item": "SOx", "value": 10.0, "limit_value": 50.0, "ratio_pct": 20.0, "at": "2026-12-10T09:00"}]}
CHECK = {"tool": "needs_check", "title": "경남 확인 요망 굴뚝", "meta": {}, "rows": [{"place": A, "item": "NOx", "ratio": 139.1}, {"place": B, "item": "SOx", "ratio": 81.3, "prob": 38}]}
REPORT = {"tool": "period_report", "title": "경남 운영 요약 리포트", "meta": {}, "rows": [{"subject": A, "nox_max": 212.37, "nox_rate": 72.0, "sox_max": 11.5}, {"subject": B, "nox_max": 90.5, "sox_max": 116.21}]}
FLOW = {"tool": "data", "title": f"{A} NOx 기준 대비(%) 평균 — 추이(1시간)별", "meta": {"item": "NOx"}, "rows": [{"g0": "2026-12-10T08:00", "v": 210.99, "top": 266.1}, {"g0": "2026-12-10T09:00", "v": 348.61, "top": 348.6}]}


def test_right_answers_pass():
    for text, res in (
        (f"**{A}**\n- NOx **208.61 ppm** (허용기준 150 ppm, 139.1%)\n- SOx 10 ppm (20.0%)", [NOW]),
        ("- 최고값: NOx **212.37 ppm** (가나에너지 굴뚝 1, 08:00) / SOx **116.21 ppm** (다라화학 진주공장 굴뚝 12, 06:00)", [REPORT]),
        (f"- {A} NOx 139.1%\n- {B} SOx 81.3%, AI 예측 점수 38%", [CHECK]),
        ("최근 NOx 추이는 211–348.6%입니다. 100% 이상이 초과입니다.", [NOW, FLOW]),
        ("수신률은 72.0%입니다.", [REPORT]),
    ):
        assert misplaced(text, res) == [], text


def test_numbers_under_the_wrong_name_are_caught():
    def lines(text, res):
        return [n for n, _why in misplaced(text, res)]

    assert lines(f"**{A} 추이**\n- NOx: 최고 266.1%\n- SOx: 최고 266.1%", [NOW, FLOW]) == [2]  # 조회하지 않은 SOx 추이에 NOx 값
    assert lines(f"- **{A}** NOx **139.1%** (초과, 212.37 ppm)", [CHECK, REPORT]) == [0]  # 다른 시각의 농도와 짝지음
    assert unpair(f"- **{A}** NOx **139.1%** (초과, 212.37 ppm)", [CHECK, REPORT]) == f"- **{A}** NOx **139.1%** (초과)"  # 굴뚝은 남긴다
    assert lines(f"{B}는 SOx 139.1%입니다.", [CHECK]) == [0]
    assert misplaced(f"{B}는 SOx 139.1%입니다.", [CHECK], "아까 139.1%라던 곳") == []  # 사용자가 말한 값


def test_prediction_is_only_said_where_it_was_looked_up():
    assert misplaced(f"**{A}**\n- 예측: 60분 안 위험 진입 예측 없음", [NOW]) and not misplaced(f"**{A}**\n- 예측: 없음", [CHECK])


def test_law_articles_and_chosen_place():
    assert uncited_law("값입니다.\n대기환경보전법 제33조, 별표 8", "별표8") == [1] and uncited_law("제 33조", "제33조(개선명령)") == []
    assert says_any("NOx 139.1%", NOW) and not says_any("위반이 아닙니다.", NOW) and says_any("값이 없습니다.", {**NOW, "rows": []})


def test_model_does_not_judge_the_law_next_to_the_checked_summary():
    text = "**가나**\n- NOx 139.1%로 부과금 대상입니다.\n\n넘은 것만으로는 법적 위반이 아닙니다. 값은 09시 측정분입니다.\n\n**법령 근거**\n- 연속 3회 이상이면 행정처분"
    assert without_law(text) == "**가나**\n- NOx 139.1%로 부과금 대상입니다.\n\n값은 09시 측정분입니다."


def test_exceeding_flow_is_not_called_free_of_exceedance():
    flow = {"tool": "data", "title": f"{A} 측정 물질 전체 기준 대비(%) 평균 — 추이(6시간)별", "meta": {}, "rows": [], "summary": {"by_item": [
        {"code": "nox", "item": "NOx", "top_pct": 266.1, "top_at": "12-07 12:30", "over": ["12-07 12시(평균 53.1%)"]}, {"code": "sox", "item": "SOx", "top_pct": 64.2, "top_at": "12-08 09:00", "over": []}]}}
    assert [n for n, _w in misplaced("- **NOx**: 최고 266.1%, 초과 구간 없음\n- SOx: 최고 64.2%, 초과 없음", [flow])] == [0]
    assert misplaced("- NOx: 최고 266.1%(12-07 12:30), 오늘은 초과 없음", [flow]) == []  # 다른 때의 이야기


def test_law_from_memory_is_caught_by_the_name_of_the_law():
    line = "- 대기환경보전법에 따라 즉시 원인 파악 및 개선 조치 의무"
    assert without_law(f"- NOx 139.1%\n{line}\n\n법령을 더 찾아 드릴까요?") == "- NOx 139.1%"
    assert uncited_law(line, "NOx 139.1%") == [0] and uncited_law(line, "대기환경보전법이 뭐야") == []
