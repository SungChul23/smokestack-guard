"""팀 운영 현황판 정의 (spec 020 research R13). 표준 라이브러리만 쓴다.

Quick 분석·대시보드 정의(Definition JSON)를 코드로 만든다. 탭 5개(모델·플랫폼·수집·데이터 계약·에이전트).
콘솔에서 고친 내용은 다음 배포에서 덮어써지므로, 화면을 바꿀 때는 이 파일을 고친다.

- 데이터셋 9개는 Terraform(infra/stacks/tms-ops-dashboard)이 만든다. 칸 이름은 아래 DATASETS와 같아야 한다.
- 기간 지표는 합계로 계산한다(회차별 비율을 평균내지 않는다). 분모가 0이면 빈 값(nullIf).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ACCOUNT = "952900391026"
REGION = "ap-northeast-2"
GRID_COLUMNS = 36  # Quick 격자 폭

# 데이터셋 식별자 → (데이터셋 ID, 칸: 형식). 형식은 Quick 형식(STRING·INTEGER·DECIMAL·DATETIME)
DATASETS: dict[str, tuple[str, dict[str, str]]] = {
    "score": ("ops-model-score", {
        "measured_at": "DATETIME", "measured_date": "DATETIME", "item": "STRING", "slot": "STRING",
        "model_id": "STRING", "threshold": "DECIMAL", "n_pred": "INTEGER", "tp": "INTEGER", "tn": "INTEGER",
        "fp": "INTEGER", "fn": "INTEGER", "unscored": "INTEGER", "reg_n": "INTEGER", "reg_abs_err_sum": "DECIMAL",
        "reg_sq_err_sum": "DECIMAL", "reg_err_sum": "DECIMAL", "reg_naive_abs_err_sum": "DECIMAL",
        "reg_entry_tp": "INTEGER", "reg_entry_fp": "INTEGER", "reg_entry_fn": "INTEGER", "reg_entry_tn": "INTEGER",
        "reg_lbl_tp": "INTEGER", "reg_lbl_fp": "INTEGER", "reg_lbl_fn": "INTEGER", "reg_lbl_tn": "INTEGER",
    }),
    "coverage": ("ops-coverage", {
        "measured_at": "DATETIME", "measured_date": "DATETIME", "item": "STRING", "reason": "STRING",
        "n_entered": "INTEGER", "n_caught": "INTEGER",
    }),
    "cases": ("ops-cases", {
        "measured_at": "DATETIME", "measured_date": "DATETIME", "item": "STRING", "case_type": "STRING",
        "stack_key": "STRING", "region": "STRING", "facility": "STRING", "stack_no": "STRING", "model_id": "STRING",
        "slot": "STRING", "stage": "STRING", "rule": "STRING", "ratio_pct": "DECIMAL", "entry_prob_60m": "DECIMAL",
        "actual_ratio_30m": "DECIMAL", "actual_ratio_60m": "DECIMAL",
    }),
    "stage": ("ops-stage", {
        "measured_at": "DATETIME", "measured_date": "DATETIME", "item": "STRING", "stage": "STRING", "n": "INTEGER",
    }),
    "run": ("ops-run", {
        "run_id": "STRING", "as_of": "DATETIME", "run_date": "DATETIME", "started_at": "DATETIME",
        "finished_at": "DATETIME", "duration_s": "DECIMAL", "invoke_ms": "INTEGER", "n_slots_ok": "INTEGER",
        "n_targets": "INTEGER", "n_eligible": "INTEGER", "n_hold": "INTEGER", "result": "STRING",
        "rules_version": "STRING",
    }),
    "collect": ("ops-collect", {
        "target_date": "DATETIME", "expected": "INTEGER", "missing_count": "INTEGER", "missing_rate": "DECIMAL",
        "source_outage_slots": "INTEGER", "ours_expected": "INTEGER", "ours_missing": "INTEGER",
        "folders_in_day": "INTEGER", "inspect_fail": "INTEGER", "meta_missing": "INTEGER", "raw_missing": "INTEGER",
        "generated_at": "STRING", "source_key": "STRING", "dt": "STRING",
    }),
    "pipeline": ("ops-pipeline", {
        "run_folder": "STRING", "kind": "STRING", "data_source": "STRING", "table_name": "STRING", "result": "STRING",
        "range_start": "DATETIME", "range_end": "DATETIME", "row_count": "INTEGER", "duplicate_keys": "INTEGER",
        "n_violations": "INTEGER", "mode": "STRING", "started_at": "STRING", "finished_at": "STRING",
        "duration_s": "DECIMAL", "source_key": "STRING", "dt": "STRING",
    }),
    # 에이전트 기록(D, 마이그레이션 302·303, RDS app 스키마). 질문·답은 가린 글 앞 500자
    "aturn": ("ops-agent-turn", {
        "conversation_id": "STRING", "answer_seq": "INTEGER", "turn_no": "INTEGER", "answered_at_kst": "DATETIME",
        "day_kst": "DATETIME", "user_sub_hash": "STRING", "request_id": "STRING", "route": "STRING", "source": "STRING",
        "status": "STRING", "tool": "STRING", "result_status": "STRING", "n_results": "INTEGER", "lead_by": "STRING",
        "asked_form": "BOOLEAN", "asked_pick": "BOOLEAN", "n_signals": "INTEGER", "signal_kinds": "STRING",
        "problem": "STRING", "latency_ms": "DECIMAL", "tokens_in": "DECIMAL", "tokens_out": "DECIMAL",
        "tokens_cache_read": "DECIMAL", "bedrock_model_calls": "INTEGER", "guardrail_calls": "INTEGER",
        "model_error": "STRING", "question_masked": "STRING", "orch_by": "STRING", "orch_domains": "STRING",
        "orch_passed": "BOOLEAN", "cost_usd_est": "DECIMAL", "answer_masked": "STRING",
    }),
    "asignal": ("ops-agent-signal", {
        "conversation_id": "STRING", "answer_seq": "INTEGER", "day_kst": "DATETIME", "user_sub_hash": "STRING",
        "route": "STRING", "tool": "STRING", "status": "STRING", "kind": "STRING", "from_tool": "STRING",
        "to_tool": "STRING", "asked": "STRING", "at_kst": "DATETIME", "question_masked": "STRING",
    }),
    "adaily": ("ops-agent-daily", {
        "day_kst": "DATETIME", "turns": "INTEGER", "users": "INTEGER", "conversations": "INTEGER", "ask_turns": "INTEGER",
        "card_turns": "INTEGER", "blocked_turns": "INTEGER", "model_down_turns": "INTEGER", "apology_turns": "INTEGER",
        "signal_turns": "INTEGER", "signal_rate_pct": "DECIMAL", "form_turns": "INTEGER", "lead_model": "INTEGER",
        "lead_template": "INTEGER", "avg_latency_ms": "DECIMAL", "p95_latency_ms": "DECIMAL",
        "bedrock_model_calls": "INTEGER", "guardrail_calls": "INTEGER", "tokens_in": "DECIMAL", "tokens_out": "DECIMAL",
        "cost_usd_est": "DECIMAL", "orch_fallback_turns": "INTEGER", "orch_passed_turns": "INTEGER",
    }),
    "agent": ("ops-agent", {
        "activity_date": "DATETIME", "event": "STRING", "n": "INTEGER", "n_blocked": "INTEGER", "n_error": "INTEGER",
        "latency_ms_avg": "DECIMAL", "latency_ms_p95": "DECIMAL", "dt": "STRING",
    }),
    "cost": ("ops-cost", {"cost_date": "DATETIME", "service": "STRING", "cost_usd": "DECIMAL", "dt": "STRING"}),
    "sfn": ("ops-sfn", {
        "run_date": "DATETIME", "state_machine": "STRING", "execution_name": "STRING", "status": "STRING",
        "started_at": "STRING", "stopped_at": "STRING", "duration_s": "DECIMAL", "error": "STRING", "dt": "STRING",
    }),
    # 연기 라이브(B, spec 105·022, R16). 수집 Lambda가 기록 버킷 + IVS 지표로 매일 만든다
    "smoke": ("ops-smoke", {
        "live_date": "DATETIME", "camera": "STRING", "camera_name": "STRING", "analysis_minutes": "INTEGER",
        "runs": "INTEGER", "events_confirmed": "INTEGER", "max_area": "DECIMAL", "broadcast_s": "DECIMAL",
        "watched_broadcast_s": "DECIMAL", "delivered_s": "DECIMAL", "peak_views": "INTEGER", "dt": "STRING",
    }),
    "smokeev": ("ops-smoke-ev", {
        "event_date": "DATETIME", "camera": "STRING", "event_id": "STRING", "run_id": "STRING", "state": "STRING",
        "start_at": "DATETIME", "confirmed_at": "DATETIME", "end_at": "DATETIME", "duration_s": "DECIMAL",
        "area_at_confirm": "DECIMAL", "max_area": "DECIMAL", "mean_area": "DECIMAL", "ended_by": "STRING",
        "has_snapshot": "INTEGER", "dt": "STRING",
    }),
    "smoke5m": ("ops-smoke-5m", {
        "view_date": "DATETIME", "camera": "STRING", "bucket_at": "DATETIME", "views_max": "INTEGER",
        "views_avg": "DECIMAL", "input_s": "DECIMAL", "delivered_s": "DECIMAL", "dt": "STRING",
    }),
}

# 계산 필드: (데이터셋, 이름, 식). 집계 식(sum 등)은 차트에서 다시 집계하지 않는다(AGGREGATED_CALCS).
# 기간 지표는 합계로 계산한다(날짜별 비율을 평균내지 않는다). 분모가 0이면 빈 값(nullIf).
ITEMS = ("nox", "sox")  # E KPI 카드는 항목마다 한 줄
# E 탭 모델 드롭다운에 보일 운영 모델 → 표시 이름(뜻). 모델을 바꾸면 여기를 고친다.
# 2026-12-07 E 최종 운영(#122·#123): 지난 모델(N4.1-C·N5.1-C·S3-C·N6.3-R·S6.2-R)은 "지난 모델 (비교용)" 한 항목으로 묶고
# 처음에는 선택하지 않는다(KPI에 섞이지 않게). 기록은 지우지 않는다
PAST_CLF = "지난 분류 모델 (비교용 · N4.1-C·N5.1-C·S3-C)"
PAST_REG = "지난 회귀 모델 (비교용 · N6.3-R·S6.2-R)"
OPERATING_MODELS = {
    "N5.2-C": "N5.2-C (NOx 분류 · 60분 안 90% 진입)",
    # 2026-12-11 E 요청: SOx 분류를 S5.1-C(대만 학습, 재현율 20~30%) → S8.1-C(국내 K-TMS 학습)로 교체해 주말 동안 지켜본다
    "S8.1-C": "S8.1-C (SOx 분류 · 국내 학습 · 60분 안 90% 진입)",
    "N6.2-R": "N6.2-R (NOx 회귀 · 변화량 방식 60분 뒤 비율)",
    "S6.3-R": "S6.3-R (SOx 회귀 · 직접 방식 60분 뒤 비율)",
}
# 바로 전 운영 모델: 드롭다운에 따로 한 항목으로 보이지만 기본 선택에는 넣지 않는다(KPI에 섞이지 않게).
# S8.1-C가 나아지지 않으면 되돌리므로 지난 모델 묶음(PAST_CLF)에 넣지 않고 나란히 비교할 수 있게 둔다
COMPARE_MODELS = {
    "S5.1-C": "S5.1-C (SOx 분류 · 대만 학습 · 12-11까지 운영, 비교용)",
}

CALCS: list[tuple[str, str, str]] = [
    # A
    ("sfn", "sfn_ok_rate", "sumIf(1, {status} = 'SUCCEEDED') / nullIf(sumIf(1, {status} <> 'RUNNING'), 0)"),
    ("sfn", "is_failed", "ifelse({status} = 'FAILED' OR {status} = 'TIMED_OUT' OR {status} = 'ABORTED', 1, 0)"),
    ("sfn", "is_ok", "ifelse({status} = 'SUCCEEDED', 1, 0)"),
    ("run", "hold_ratio", "sum({n_hold}) / nullIf(sum({n_targets}), 0)"),
    ("cost", "this_month_usd", "ifelse(truncDate('MM', {cost_date}) = truncDate('MM', now()), {cost_usd}, 0)"),
    ("cost", "month_usd_sum", "sumIf({cost_usd}, truncDate('MM', {cost_date}) = truncDate('MM', now()))"),
    # B
    ("collect", "ours_rate", "sum({ours_missing}) / nullIf(sum({ours_expected}), 0)"),
    ("collect", "all_rate", "sum({missing_count}) / nullIf(sum({expected}), 0)"),
    # C
    ("pipeline", "check_pass_rate",
     "sumIf(1, {kind} = 'check' AND {result} = 'passed') / nullIf(sumIf(1, {kind} = 'check'), 0)"),
    ("pipeline", "build_ok_rate",
     "sumIf(1, {kind} <> 'check' AND {result} = 'succeeded') / nullIf(sumIf(1, {kind} <> 'check'), 0)"),
    ("pipeline", "is_problem", "ifelse({result} = 'succeeded' OR {result} = 'passed', 0, 1)"),
    # D
    ("agent", "ask_n", "ifelse({event} = 'agent_ask', {n}, 0)"),
    ("agent", "ask_error_rate", "sumIf({n_error}, {event} = 'agent_ask') / nullIf(sumIf({n}, {event} = 'agent_ask'), 0)"),
    ("agent", "ask_p95_max", "maxIf({latency_ms_p95}, {event} = 'agent_ask')"),
    # D 에이전트 기록(RDS). 비율·백분위는 기간 전체 턴에서 다시 계산한다(날짜별 값을 평균내지 않음)
    ("aturn", "a_turns", "count({answer_seq})"),
    ("aturn", "a_users", "distinct_count({user_sub_hash})"),
    ("aturn", "a_p95_ms", "percentileCont({latency_ms}, 95)"),
    ("aturn", "a_fail_rate", "sumIf(1, {problem} = 'model_down') / nullIf(count({answer_seq}), 0)"),
    ("aturn", "a_signal_rate", "sumIf(1, {n_signals} > 0) / nullIf(count({answer_seq}), 0)"),
    ("aturn", "a_cost", "sum({cost_usd_est})"),
    ("aturn", "a_block_rate", "sumIf(1, {route} = 'blocked') / nullIf(count({answer_seq}), 0)"),
    ("aturn", "a_guard_per_turn", "sum({guardrail_calls}) / nullIf(count({answer_seq}), 0)"),
    ("agent", "guard_p95_max", "maxIf({latency_ms_p95}, {event} = 'agent_guard')"),
    # E (KPI는 NOx, 표는 항목별)
    ("score", "positives", "sum({tp}) + sum({fn})"),  # 모델이 본 실제 진입 = 재현율 분모
    ("score", "alerts", "sum({tp}) + sum({fp})"),  # 경고 = 정밀도 분모
    ("score", "recall", "sum({tp}) / nullIf(sum({tp}) + sum({fn}), 0)"),
    ("score", "precision", "sum({tp}) / nullIf(sum({tp}) + sum({fp}), 0)"),
    ("score", "fp_per_run", "sum({fp}) / nullIf(distinct_count({measured_at}), 0)"),
    # E 회귀 슬롯 (013): 오차는 %p(배출 허용 기준 대비 비율의 차이)
    ("score", "reg_mae", "sum({reg_abs_err_sum}) / nullIf(sum({reg_n}), 0)"),
    ("score", "reg_rmse", "sqrt(sum({reg_sq_err_sum}) / nullIf(sum({reg_n}), 0))"),
    ("score", "reg_bias", "sum({reg_err_sum}) / nullIf(sum({reg_n}), 0)"),
    ("score", "reg_naive_mae", "sum({reg_naive_abs_err_sum}) / nullIf(sum({reg_n}), 0)"),
    ("score", "reg_gain", "1 - sum({reg_abs_err_sum}) / nullIf(sum({reg_naive_abs_err_sum}), 0)"),
    ("score", "reg_entry_pos", "sum({reg_entry_tp}) + sum({reg_entry_fn})"),
    ("score", "reg_entry_recall", "sum({reg_entry_tp}) / nullIf(sum({reg_entry_tp}) + sum({reg_entry_fn}), 0)"),
    ("score", "reg_entry_precision", "sum({reg_entry_tp}) / nullIf(sum({reg_entry_tp}) + sum({reg_entry_fp}), 0)"),
    # E 탭 모델 드롭다운용: 분류·회귀 모델을 따로 고른다(분류 지표에 회귀 모델이 섞여 "데이터 없음"이 되지 않게)
    # 운영 모델은 이름(뜻)으로, 지난 모델은 한 항목(PAST_*)으로 묶는다. 기본 선택은 운영 모델만(OPERATING_MODELS).
    # 지난 모델을 고르면 채점 표에는 model_id별로 따로 나온다
    ("score", "clf_model", "ifelse(" + ", ".join(
        f"right({{slot}}, 4) = '_clf' AND {{model_id}} = '{m}', '{label}'"
        for m, label in {**OPERATING_MODELS, **COMPARE_MODELS}.items() if m.endswith("-C"))
        + f", right({{slot}}, 4) = '_clf', '{PAST_CLF}', '')"),
    ("score", "reg_model", "ifelse(" + ", ".join(
        f"right({{slot}}, 4) = '_reg' AND {{model_id}} = '{m}', '{label}'"
        for m, label in OPERATING_MODELS.items() if m.endswith("-R"))
        + f", right({{slot}}, 4) = '_reg', '{PAST_REG}', '')"),
    # 014 보조: 분류 라벨(+30 또는 +60분 ≥ 90) 기준 회귀 진입 재현율. 분류와 나란히 볼 때만
    # B 연기 라이브: 송출 효율 = 송출한 시간 중 그 1분에 시청자가 있던 시간 (보는 사람이 있을 때만 송출, R16)
    ("smoke", "broadcast_eff", "sum({watched_broadcast_s}) / nullIf(sum({broadcast_s}), 0)"),
    ("smoke", "broadcast_h", "sum({broadcast_s}) / 3600"),
    ("smoke", "analysis_h", "sum({analysis_minutes}) / 60"),
    ("smoke", "viewer_h", "sum({delivered_s}) / 3600"),
    ("score", "reg_lbl_recall", "sum({reg_lbl_tp}) / nullIf(sum({reg_lbl_tp}) + sum({reg_lbl_fn}), 0)"),
    *[c for it in ITEMS for c in (
        ("score", f"recall_{it}",
         f"sumIf({{tp}}, {{item}} = '{it}') / nullIf(sumIf({{tp}} + {{fn}}, {{item}} = '{it}'), 0)"),
        ("score", f"precision_{it}",
         f"sumIf({{tp}}, {{item}} = '{it}') / nullIf(sumIf({{tp}} + {{fp}}, {{item}} = '{it}'), 0)"),
        ("score", f"fp_per_run_{it}",
         f"sumIf({{fp}}, {{item}} = '{it}') / nullIf(distinct_countIf({{measured_at}}, {{item}} = '{it}'), 0)"),
        ("coverage", f"seen_ratio_{it}",
         (f"sumIf({{n_entered}}, {{reason}} = '모델이 봄' AND {{item}} = '{it}') "
          f"/ nullIf(sumIf({{n_entered}}, {{item}} = '{it}'), 0)")),
        # 전체 관측 진입 대비 탐지율: 상태 이상·이력 부족으로 모델이 못 본 진입까지 분모에 넣는다(재현율과 따로 유지)
        ("coverage", f"caught_all_{it}",
         f"sumIf({{n_caught}}, {{item}} = '{it}') / nullIf(sumIf({{n_entered}}, {{item}} = '{it}'), 0)"),
        # 판정 규칙 v2(#123): 실제 판정에 나간 AI 사전 예측(rule = model_entry). 사례 뷰에는 채점된 행(잡음·헛경보)만 있다
        ("cases", f"ai_alerts_{it}",
         f"countIf({{stack_key}}, {{rule}} = 'model_entry' AND {{item}} = '{it}')"),
        ("cases", f"ai_hit_{it}",
         (f"countIf({{stack_key}}, {{rule}} = 'model_entry' AND {{case_type}} = '잡음' AND {{item}} = '{it}') "
          f"/ nullIf(countIf({{stack_key}}, {{rule}} = 'model_entry' AND {{item}} = '{it}'), 0)")),
    )],
]
CALC_EXPR = {name: expr for _, name, expr in CALCS}
AGGREGATED_CALCS = {name for _, name, expr in CALCS if re.match(r"^(sum|max|count|distinct|avg|percentile)", expr, re.IGNORECASE)
                    or "/ nullIf" in expr}

GREEN, RED, AMBER = "#1E8E3E", "#D23B3C", "#B7791F"  # 테마·목표 기준선 색


# ── 필드 ──────────────────────────────────────────────────────────────────────────────

def _col(ds: str, name: str) -> dict:
    return {"DataSetIdentifier": ds, "ColumnName": name}


def _fmt(kind: str | None, places: int = 0) -> dict | None:
    dp = {"DecimalPlacesConfiguration": {"DecimalPlaces": places}}
    if kind == "pct":
        return {"FormatConfiguration": {"PercentageDisplayFormatConfiguration": dp}}
    if kind == "usd":
        return {"FormatConfiguration": {"CurrencyDisplayFormatConfiguration": {"Symbol": "USD", **dp}}}
    if kind == "num":
        return {"FormatConfiguration": {"NumberDisplayFormatConfiguration": dp}}
    return None


DATE_FORMAT = {"DAY": "MM/DD", "HOUR": "MM/DD HH:00", "MINUTE": "MM/DD HH:mm"}  # 축 글자를 짧게(연도 생략)


def _time_sort(category: dict) -> dict:
    """날짜 축이면 왼쪽(과거) → 오른쪽(최신)으로 고정한다. Quick 기본은 값 크기순이라 그래프마다 달랐다"""
    if "DateDimensionField" in category:
        fid = category["DateDimensionField"]["FieldId"]
        return {"CategorySort": [{"FieldSort": {"FieldId": fid, "Direction": "ASC"}}]}
    return {}


def dim(fid: str, ds: str, name: str, date: str | None = None) -> dict:
    """차원(묶는 칸). date를 주면 날짜 단위(DAY·MINUTE 등)로 묶는다."""
    if date:
        return {"DateDimensionField": {"FieldId": fid, "Column": _col(ds, name), "DateGranularity": date,
                                       "FormatConfiguration": {"DateTimeFormat": DATE_FORMAT.get(date, "MM/DD")}}}
    return {"CategoricalDimensionField": {"FieldId": fid, "Column": _col(ds, name)}}


def num(fid: str, ds: str, name: str, agg: str = "SUM", fmt: str | None = "num", places: int = 0) -> dict:
    """숫자 값. 집계 계산 필드면 집계를 붙이지 않는다."""
    field: dict = {"FieldId": fid, "Column": _col(ds, name)}
    if name not in AGGREGATED_CALCS:
        field["AggregationFunction"] = {"SimpleNumericalAggregation": agg}
    if (f := _fmt(fmt, places)) is not None:
        field["FormatConfiguration"] = f
    return {"NumericalMeasureField": field}


def count(fid: str, ds: str, name: str, distinct: bool = False) -> dict:
    return {"CategoricalMeasureField": {"FieldId": fid, "Column": _col(ds, name),
                                        "AggregationFunction": "DISTINCT_COUNT" if distinct else "COUNT"}}


def raw(fid: str, ds: str, name: str) -> dict:
    """집계하지 않는 표의 칸"""
    return {"FieldId": fid, "Column": _col(ds, name)}


# ── 시각화 ─────────────────────────────────────────────────────────────────────────────

def _title(text: str, sub: str | None = None) -> dict:
    out = {"Title": {"Visibility": "VISIBLE", "FormatText": {"PlainText": text}}}
    if sub:
        out["Subtitle"] = {"Visibility": "VISIBLE", "FormatText": {"PlainText": sub}}
    return out


def _labels(labels: dict[str, str]) -> dict:
    return {"SelectedFieldOptions": [{"FieldId": f, "CustomLabel": t} for f, t in labels.items()]}


def kpi(vid: str, title: str, value: dict, sub: str | None = None) -> dict:
    """KPI 카드. 목표는 부제에 적는다.

    조건부 색은 쓰지 않는다: Quick은 값만 있는 KPI에 비교 조건(<= 등) 색을 허용하지 않고, 대부분 이유 없는
    INTERNAL_FAILURE로 실패한다(2026-12-02 probe.py, research R14).
    """
    return {"KPIVisual": {"VisualId": vid, **_title(title, sub),
                          "ChartConfiguration": {"FieldWells": {"Values": [value]}}}}


def _target_line(value: float, label: str) -> list[dict]:
    return [{"Status": "ENABLED",
             "DataConfiguration": {"StaticConfiguration": {"Value": value}, "AxisBinding": "PRIMARY_YAXIS"},
             "StyleConfiguration": {"Pattern": "DASHED", "Color": RED},
             "LabelConfiguration": {"CustomLabelConfiguration": {"CustomLabel": label}, "FontColor": RED,
                                    "HorizontalPosition": "RIGHT", "VerticalPosition": "ABOVE"}}]


def table(vid: str, title: str, group: list[dict], values: list[dict], labels: dict[str, str],
          sort: tuple[str, str] | None = None, sub: str | None = None) -> dict:
    cfg: dict = {"FieldWells": {"TableAggregatedFieldWells": {"GroupBy": group, "Values": values}},
                 "FieldOptions": _labels(labels)}
    if sort:
        cfg["SortConfiguration"] = {"RowSort": [{"FieldSort": {"FieldId": sort[0], "Direction": sort[1]}}]}
    return {"TableVisual": {"VisualId": vid, **_title(title, sub), "ChartConfiguration": cfg}}


def rows(vid: str, title: str, cols: list[dict], labels: dict[str, str],
         sort: tuple[str, str] | None = None, sub: str | None = None) -> dict:
    """한 행씩 보여 주는 표(사례 목록·실행 기록)"""
    cfg: dict = {"FieldWells": {"TableUnaggregatedFieldWells": {"Values": cols}}, "FieldOptions": _labels(labels)}
    if sort:
        cfg["SortConfiguration"] = {"RowSort": [{"FieldSort": {"FieldId": sort[0], "Direction": sort[1]}}]}
    return {"TableVisual": {"VisualId": vid, **_title(title, sub), "ChartConfiguration": cfg}}


def bar(vid: str, title: str, category: dict, values: list[dict], color: dict | None = None,
        horizontal: bool = False, sub: str | None = None, stacked: bool = False) -> dict:
    wells: dict = {"Category": [category], "Values": values}
    if color:
        wells["Colors"] = [color]
    sort = _time_sort(category)
    return {"BarChartVisual": {"VisualId": vid, **_title(title, sub), "ChartConfiguration": {
        "FieldWells": {"BarChartAggregatedFieldWells": wells},
        **({"SortConfiguration": sort} if sort else {}),
        "Orientation": "HORIZONTAL" if horizontal else "VERTICAL",
        "BarsArrangement": "STACKED" if (color or stacked) else "CLUSTERED",
        "DataLabels": {"Visibility": "VISIBLE"},
    }}}


def line(vid: str, title: str, x: dict, values: list[dict], color: dict | None = None,
         sub: str | None = None, target: tuple[float, str] | None = None) -> dict:
    wells: dict = {"Category": [x], "Values": values}
    if color:
        wells["Colors"] = [color]
    cfg: dict = {"FieldWells": {"LineChartAggregatedFieldWells": wells}, "Type": "LINE"}
    if sort := _time_sort(x):
        cfg["SortConfiguration"] = sort
    if target:
        cfg["ReferenceLines"] = _target_line(*target)
    return {"LineChartVisual": {"VisualId": vid, **_title(title, sub), "ChartConfiguration": cfg}}


def visual_id(v: dict) -> str:
    return next(iter(v.values()))["VisualId"]


# ── 시트 ──────────────────────────────────────────────────────────────────────────────

OUTAGES = Path(__file__).resolve().parents[2] / "ops-collect" / "source_outages.json"
HEADER_ROWS = 7


def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def header(code: str, title: str, job: str, mission: str, kpis: list[tuple[str, str, str]],
           data: str, note: str | None = None) -> str:
    """역할 머리말: 하는 일, 한 줄 미션, KPI(이름 · 정의 · 목표). 목표에 (안)이 붙으면 담당이 확정하기 전 제안."""
    lines = [f'<block><inline font-size="20px"><b>{code} · {_esc(title)}</b></inline></block>',
             f"<block><b>하는 일</b>  {_esc(job)}</block>",
             f"<block><b>미션</b>  {_esc(mission)}</block>",
             f"<block><b>데이터·갱신</b>  {_esc(data)}</block>",
             "<block><b>KPI</b></block>"]
    lines += [f"<block>• <b>{_esc(n)}</b> — {_esc(d)}  [목표 {_esc(t)}]</block>" for n, d, t in kpis]
    if note:
        lines.append(f'<block><inline font-size="12px">{_esc(note)}</inline></block>')
    return "<text-box>" + "".join(lines) + "</text-box>"


def sheet(sid: str, name: str, head: str, layout: list[list[tuple[dict, int]]], heights: list[int]) -> dict:
    """layout: 줄마다 (시각화, 폭) 목록. 맨 위에 역할 머리말."""
    text_id = f"{sid}-head"
    elements = [{"ElementId": text_id, "ElementType": "TEXT_BOX",
                 "ColumnIndex": 0, "ColumnSpan": GRID_COLUMNS, "RowIndex": 0, "RowSpan": HEADER_ROWS}]
    visuals, row = [], HEADER_ROWS
    for line_items, h in zip(layout, heights, strict=True):
        col = 0
        for v, w in line_items:
            visuals.append(v)
            elements.append({"ElementId": visual_id(v), "ElementType": "VISUAL",
                             "ColumnIndex": col, "ColumnSpan": w, "RowIndex": row, "RowSpan": h})
            col += w
        row += h
    return {
        "SheetId": sid, "Name": name, "ContentType": "INTERACTIVE",
        "TextBoxes": [{"SheetTextBoxId": text_id, "Content": head}],
        "Visuals": visuals,
        "Layouts": [{"Configuration": {"GridLayout": {
            "Elements": elements,
            "CanvasSizeOptions": {"ScreenCanvasSizeOptions": {"ResizeOption": "RESPONSIVE"}},
        }}}],
    }


def a_platform() -> dict:
    f = "sfn"
    k_ok = kpi("a-k-ok", "파이프라인 실행 성공률", num("a-k-ok-v", f, "sfn_ok_rate", fmt="pct", places=1),
               sub="상태 머신 3개 · 목표 ≥ 99%")
    k_fail = kpi("a-k-fail", "실패 실행", num("a-k-fail-v", f, "is_failed"), sub="실패·시간 초과·중단 · 목표 0")
    k_cost = kpi("a-k-cost", "이번 달 비용", num("a-k-cost-v", "cost", "month_usd_sum", fmt="usd", places=2),
                 sub="크레딧 빼기 전 · 목표 ≤ $200")
    k_hold = kpi("a-k-hold", "추론 판단 보류 비율", num("a-k-hold-v", "run", "hold_ratio", fmt="pct", places=1),
                 sub="참고 · 상태 이상·이력 부족")
    per_sm = table(
        "a-sm", "상태 머신별 실행",
        [dim("a-sm-name", f, "state_machine")],
        [count("a-sm-n", f, "execution_name"), num("a-sm-ok", f, "is_ok"), num("a-sm-fail", f, "is_failed"),
         num("a-sm-rate", f, "sfn_ok_rate", fmt="pct", places=1),
         num("a-sm-avg", f, "duration_s", agg="AVERAGE", places=0), num("a-sm-max", f, "duration_s", agg="MAX")],
        {"a-sm-name": "상태 머신", "a-sm-n": "실행", "a-sm-ok": "성공", "a-sm-fail": "실패", "a-sm-rate": "성공률",
         "a-sm-avg": "평균(초)", "a-sm-max": "최대(초)"},
        sub="tms-inference 추론(30분) · tms-silver2-ktms Silver·ML-ready·계약 검사(매일) · tms-dashboard-load RDS 적재(30분+매일)",
    )
    errors = table(
        "a-err", "실패 원인",
        [dim("a-err-sm", f, "state_machine"), dim("a-err-st", f, "status"), dim("a-err-e", f, "error")],
        [num("a-err-n", f, "is_failed")],
        {"a-err-sm": "상태 머신", "a-err-st": "상태", "a-err-e": "오류", "a-err-n": "건수"},
        sort=("a-err-n", "DESC"),
    )
    by_day = bar("a-day", "날짜별 실행 결과", dim("a-day-d", f, "run_date", date="DAY"),
                 [count("a-day-n", f, "execution_name")], color=dim("a-day-st", f, "status"))
    dur = line("a-dur", "날짜별 평균 소요(초)", dim("a-dur-d", f, "run_date", date="DAY"),
               [num("a-dur-v", f, "duration_s", agg="AVERAGE", places=0)], color=dim("a-dur-sm", f, "state_machine"))
    r = "run"
    runs = rows(
        "a-runs", "추론 실행 상세 (성공한 실행)",
        [raw("a-r-asof", r, "as_of"), raw("a-r-dur", r, "duration_s"), raw("a-r-inv", r, "invoke_ms"),
         raw("a-r-slots", r, "n_slots_ok"), raw("a-r-tgt", r, "n_targets"), raw("a-r-elig", r, "n_eligible"),
         raw("a-r-hold", r, "n_hold"), raw("a-r-rules", r, "rules_version")],
        {"a-r-asof": "기준 시각", "a-r-dur": "소요(초)", "a-r-inv": "모델 호출(ms)", "a-r-slots": "성공 슬롯",
         "a-r-tgt": "대상", "a-r-elig": "모델 대상", "a-r-hold": "판단 보류", "a-r-rules": "규칙 버전"},
        sort=("a-r-asof", "DESC"),
    )
    stages = bar("a-stage", "날짜별 판정 분포", dim("a-st-date", "stage", "measured_date", date="DAY"),
                 [num("a-st-n", "stage", "n")], color=dim("a-st-stage", "stage", "stage"))
    cost_day = line("a-cost-day", "일 비용", dim("a-cd-date", "cost", "cost_date", date="DAY"),
                    [num("a-cd-usd", "cost", "cost_usd", fmt="usd", places=2)])
    cost_svc = bar("a-cost-svc", "서비스별 비용 (기간 합계)", dim("a-cs-svc", "cost", "service"),
                   [num("a-cs-usd", "cost", "cost_usd", fmt="usd", places=2)], horizontal=True)
    head = header(
        "A", "플랫폼·AWS·통합",
        "AWS 계정·네트워크·Terraform, 수집 → Silver → RDS 적재 → 추론으로 이어지는 파이프라인과 서비스 인프라, 비용",
        "모두가 같은 환경에서, AWS든 대체 경로든 끊김 없이 돌게 한다",
        [("파이프라인 실행 성공률", "상태 머신 3개(추론·Silver·RDS 적재)의 끝난 실행 중 성공 비율", "≥ 99%"),
         ("실패 실행", "실패·시간 초과·중단된 실행 수", "0"),
         ("이번 달 비용", "비용 탐색기, 크레딧·환불 빼기 전", "≤ $200")],
        data="Step Functions 실행 기록(추론·Silver·RDS 적재)·비용 탐색기 → 수집 Lambda tms-ops-collect 매일 10:00(어제 하루치) → Quick 11:00 반영. 오늘 것은 내일 보인다. 추론 실행 상세·판정 분포는 RDS ml.* → Quick 30분마다",
        note="상태 머신 실행 기록은 AWS가 90일 보관한다.",
    )
    return sheet("a", "A · 플랫폼", head,
                 [[(k_ok, 9), (k_fail, 9), (k_cost, 9), (k_hold, 9)], [(per_sm, 22), (errors, 14)],
                  [(by_day, 18), (dur, 18)], [(runs, 36)], [(stages, 36)], [(cost_day, 18), (cost_svc, 18)]],
                 [4, 7, 8, 9, 8, 9])


def _outage_note() -> str:
    items = json.loads(OUTAGES.read_text(encoding="utf-8"))
    if not items:
        return "등록된 공단 쪽 장애 없음."
    return "공단 쪽 장애 등록: " + " / ".join(f"{o['start']} ~ {o['end']} ({o['reason']})" for o in items) \
        + ". 원본 숫자는 지우지 않고 따로 센다. 근거는 services/ops-collect/source_outages.json"


def b_collect() -> dict:
    c = "collect"
    k_ours = kpi("b-k-ours", "누락률 (수집 책임)", num("b-k-ours-v", c, "ours_rate", fmt="pct", places=2),
                 sub="공단 장애 칸 제외 · 목표 ≤ 1%")
    k_all = kpi("b-k-all", "전체 누락률 (참고)", num("b-k-all-v", c, "all_rate", fmt="pct", places=2),
                sub="공단 장애 포함")
    k_out = kpi("b-k-out", "공단 장애 칸", num("b-k-out-v", c, "source_outage_slots"), sub="API가 데이터를 주지 않은 칸")
    k_miss = kpi("b-k-miss", "수집 책임 누락 칸", num("b-k-miss-v", c, "ours_missing"), sub="목표 기준 1% 이하")
    stack = bar("b-stack", "날짜별 누락 칸 (원인별)", dim("b-st-d", c, "target_date", date="DAY"),
                [num("b-st-ours", c, "ours_missing"), num("b-st-out", c, "source_outage_slots")], stacked=True,
                sub="하루 48칸(30분마다)")
    trend = line("b-trend", "날짜별 누락률 (수집 책임)", dim("b-tr-d", c, "target_date", date="DAY"),
                 [num("b-tr-v", c, "ours_rate", fmt="pct", places=2)], target=(0.01, "목표 1%"))
    days = table(
        "b-days", "날짜별 상세",
        [dim("b-d-date", c, "target_date", date="DAY")],
        [num("b-d-exp", c, "expected"), num("b-d-miss", c, "missing_count"), num("b-d-out", c, "source_outage_slots"),
         num("b-d-ours", c, "ours_missing"), num("b-d-rate", c, "ours_rate", fmt="pct", places=2),
         num("b-d-insp", c, "inspect_fail"), num("b-d-raw", c, "raw_missing")],
        {"b-d-date": "날짜", "b-d-exp": "기대 칸", "b-d-miss": "누락 칸", "b-d-out": "공단 장애", "b-d-ours": "수집 책임",
         "b-d-rate": "누락률(수집 책임)", "b-d-insp": "점검 실패", "b-d-raw": "원문 없음"},
        sort=("b-d-date", "DESC"),
    )
    head = header(
        "B", "수집·Bronze",
        "한국환경공단 CleanSYS 공개 API를 10분마다 받아 원본을 S3에 그대로 보존(Bronze)한다. 공개 API는 지난 값을 다시 주지 않는다",
        "놓친 데이터는 다시 못 받는다 — 누락을 1% 이하로",
        [("누락률 (수집 책임)", "(누락 칸 − 공단 장애 칸) / (기대 칸 − 공단 장애 칸). 30분 칸에 확정 원본(_SUCCESS)이 없으면 누락",
          "≤ 1%"),
         ("전체 누락률", "공단 장애까지 포함한 참고값", "없음")],
        data="S3 수집 누락률 리포트(reports/missing_rate/, 매일 새벽 생성) → 수집 Lambda tms-ops-collect 매일 10:00(어제 하루치) → Quick 11:00 반영. 오늘 것은 내일 보인다",
        note=_outage_note(),
    )
    return sheet("b", "B · 수집", head,
                 [[(k_ours, 9), (k_all, 9), (k_out, 9), (k_miss, 9)], [(stack, 18), (trend, 18)], [(days, 36)]],
                 [4, 8, 10])


def c_contract() -> dict:
    p = "pipeline"
    k_check = kpi("c-k-check", "계약 검사 통과율", num("c-k-check-v", p, "check_pass_rate", fmt="pct", places=1),
                  sub="ML-ready 계약 검사 · 목표 100%")
    k_build = kpi("c-k-build", "Silver·ML-ready 성공률", num("c-k-build-v", p, "build_ok_rate", fmt="pct", places=1),
                  sub="실측·합성 · 목표 100%")
    k_dup = kpi("c-k-dup", "중복 키 (최대)", num("c-k-dup-v", p, "duplicate_keys", agg="MAX"), sub="목표 0")
    k_viol = kpi("c-k-viol", "계약 위반 수", num("c-k-viol-v", p, "n_violations"), sub="목표 0")
    by_day = bar("c-day", "날짜별 실행 결과", dim("c-day-dt", p, "dt"), [count("c-day-n", p, "run_folder")],
                 color=dim("c-day-res", p, "result"))
    by_kind = table(
        "c-kind", "종류·출처별",
        [dim("c-kd-kind", p, "kind"), dim("c-kd-src", p, "data_source"), dim("c-kd-res", p, "result")],
        [count("c-kd-n", p, "run_folder"), num("c-kd-dup", p, "duplicate_keys", agg="MAX"),
         num("c-kd-viol", p, "n_violations", agg="SUM")],
        {"c-kd-kind": "종류", "c-kd-src": "출처", "c-kd-res": "결과", "c-kd-n": "실행 수",
         "c-kd-dup": "중복 키(최대)", "c-kd-viol": "위반 수"},
    )
    runs = rows(
        "c-runs", "실행 기록",
        [raw("c-r-start", p, "started_at"), raw("c-r-kind", p, "kind"), raw("c-r-src", p, "data_source"),
         raw("c-r-table", p, "table_name"), raw("c-r-res", p, "result"), raw("c-r-rows", p, "row_count"),
         raw("c-r-dup", p, "duplicate_keys"), raw("c-r-viol", p, "n_violations"), raw("c-r-dur", p, "duration_s")],
        {"c-r-start": "시작(UTC)", "c-r-kind": "종류", "c-r-src": "출처", "c-r-table": "테이블", "c-r-res": "결과",
         "c-r-rows": "행 수", "c-r-dup": "중복 키", "c-r-viol": "위반", "c-r-dur": "소요(초)"},
        sort=("c-r-start", "DESC"),
    )
    head = header(
        "C", "데이터 계약·Silver·Iceberg",
        "원본을 정제한 Silver와 학습용 ML-ready 테이블(Iceberg)을 매일 만들고, 칸·형식·키 규칙(데이터 계약)을 검사한다",
        "모두가 같은 약속(계약)으로 데이터를 읽고 쓰게 한다",
        [("계약 검사 통과율", "ML-ready 계약 검사 중 passed 비율", "100%"),
         ("Silver·ML-ready 성공률", "실측·합성 테이블 만들기 중 succeeded 비율", "100%"),
         ("중복 키·계약 위반", "Silver 중복 키 최대값, 계약 검사 위반 수", "0")],
        data="S3 실행 기록 silver2/_runs/(Silver·ML-ready 만들기, 계약 검사) → 수집 Lambda tms-ops-collect 매일 10:00(어제 하루치) → Quick 11:00 반영. 오늘 것은 내일 보인다",
        note="실행 자체(상태 머신 tms-silver2-ktms)의 성공·소요는 A 탭에서 본다. 이 탭은 데이터가 약속을 지켰는지를 본다.",
    )
    return sheet("c", "C · 데이터 계약", head,
                 [[(k_check, 9), (k_build, 9), (k_dup, 9), (k_viol, 9)], [(by_day, 20), (by_kind, 16)], [(runs, 36)]],
                 [4, 9, 10])


def d_agent() -> dict:
    t, g, dd = "aturn", "asignal", "adaily"
    k_turns = kpi("d-k-turns", "질문 수", num("d-k-turns-v", t, "a_turns"), sub="카드·자유 입력·차단 모두(답 한 턴)")
    k_users = kpi("d-k-users", "사용자", num("d-k-users-v", t, "a_users"), sub="기간 안 고유 사용자")
    k_p95 = kpi("d-k-p95", "응답 시간 p95 (ms)", num("d-k-p95-v", t, "a_p95_ms", places=0),
                sub="목표(안) ≤ 10,000ms")
    k_fail = kpi("d-k-fail", "실패율", num("d-k-fail-v", t, "a_fail_rate", fmt="pct", places=1),
                 sub="모델 실패·지연으로 못 답함 · 목표(안) ≤ 2%")
    k_sig = kpi("d-k-sig", "반응 신호 비율", num("d-k-sig-v", t, "a_signal_rate", fmt="pct", places=1),
                sub="다르게 묻기·새 대화 등")
    k_cost = kpi("d-k-cost", "추정 비용", num("d-k-cost-v", t, "a_cost", fmt="usd", places=2),
                 sub="Haiku 단가 추정 · 실제 청구는 A 탭")
    k_block = kpi("d-k-block", "차단 비율", num("d-k-block-v", t, "a_block_rate", fmt="pct", places=1),
                  sub="정규식 가드·Bedrock 가드레일이 막은 턴")
    k_guard = kpi("d-k-guard", "턴당 가드레일 호출", num("d-k-guard-v", t, "a_guard_per_turn", places=2),
                  sub="입력·출력 검사(보통 2회)")
    k_gp95 = kpi("d-k-gp95", "가드레일 응답 p95 (ms)", num("d-k-gp95-v", "agent", "guard_p95_max", places=0),
                 sub="서버 로그 하루 요약의 최댓값(다음 날 반영)")
    daily = line("d-daily", "하루 질문·반응 신호·차단", dim("d-dl-d", dd, "day_kst", date="DAY"),
                 [num("d-dl-turns", dd, "turns"), num("d-dl-sig", dd, "signal_turns"),
                  num("d-dl-block", dd, "blocked_turns")])
    cost = bar("d-cost", "하루 추정 비용", dim("d-cs-d", dd, "day_kst", date="DAY"),
               [num("d-cs-usd", dd, "cost_usd_est", fmt="usd", places=3)])
    domains = bar("d-dom", "처리 분야", dim("d-dom-d", t, "orch_domains"), [count("d-dom-n", t, "conversation_id")],
                  horizontal=True, sub="data·decision·law·general(안전망)·fixed(고정 계획)")
    problems = bar("d-prob", "문제 분류", dim("d-prob-p", t, "problem"), [count("d-prob-n", t, "conversation_id")],
                   horizontal=True, sub="model_down·apology·signal·none")
    signals = bar("d-sig", "반응 신호 종류", dim("d-sig-k", g, "kind"), [count("d-sig-n", g, "conversation_id")],
                  horizontal=True)
    tools = table(
        "d-tools", "도구별 (첫 도구 기준)",
        [dim("d-tl-tool", t, "tool")],
        [count("d-tl-n", t, "conversation_id"), num("d-tl-res", t, "n_results", agg="AVERAGE", places=1),
         num("d-tl-p95", t, "a_p95_ms", places=0), num("d-tl-calls", t, "bedrock_model_calls", agg="AVERAGE", places=1),
         num("d-tl-cost", t, "cost_usd_est", fmt="usd", places=3), num("d-tl-sig", t, "n_signals")],
        {"d-tl-tool": "도구", "d-tl-n": "턴", "d-tl-res": "결과 수(평균)", "d-tl-p95": "p95(ms)",
         "d-tl-calls": "모델 호출(평균)", "d-tl-cost": "추정 비용", "d-tl-sig": "반응 신호"},
        sort=("d-tl-n", "DESC"),
        sub="한 턴에 도구를 여러 개 쓰면 첫 도구만 이름이 남고 나머지는 결과 수로 센다",
    )
    turns = rows(
        "d-turns", "질문 목록",
        [raw("d-q-at", t, "answered_at_kst"), raw("d-q-route", t, "route"), raw("d-q-q", t, "question_masked"),
         raw("d-q-a", t, "answer_masked"), raw("d-q-tool", t, "tool"), raw("d-q-res", t, "n_results"),
         raw("d-q-dom", t, "orch_domains"), raw("d-q-by", t, "orch_by"), raw("d-q-st", t, "status"),
         raw("d-q-prob", t, "problem"), raw("d-q-ms", t, "latency_ms"), raw("d-q-calls", t, "bedrock_model_calls"),
         raw("d-q-cost", t, "cost_usd_est")],
        {"d-q-at": "시각", "d-q-route": "경로", "d-q-q": "질문(가림)", "d-q-a": "답(가림, 앞 500자)", "d-q-tool": "첫 도구",
         "d-q-res": "결과 수", "d-q-dom": "분야", "d-q-by": "분류 방식", "d-q-st": "답 상태", "d-q-prob": "문제",
         "d-q-ms": "지연(ms)", "d-q-calls": "모델 호출", "d-q-cost": "추정 비용"},
        sort=("d-q-at", "DESC"),
    )
    head = header(
        "D", "분석·화면·RAG",
        "관제 화면(대시보드)과 질문에 답하는 에이전트(카드·자유 입력, 법령 근거 검색)를 만든다",
        "결과를 보이게, 설명되게 한다",
        [("실패율", "모델 실패·지연으로 답하지 못한 턴 비율(기간 전체 턴에서 계산)", "(안) ≤ 2%"),
         ("응답 시간 p95", "답 한 턴 처리 시간의 95번째 백분위(기간 전체 턴에서 계산)", "(안) ≤ 10초"),
         ("반응 신호 비율", "다르게 묻기·새 대화 등 원한 답이 아니었을 수 있는 턴 비율(참고)", "없음")],
        data="에이전트 대화 기록(RDS app 뷰) → Quick 30분마다. 가드레일 활동(서버 로그 /tms/app/agent) → 수집 Lambda tms-ops-collect 매일 10:00(어제 하루치) → Quick 11:00 반영. 오늘 것은 내일 보인다",
        note="(안)은 D가 확정하기 전 제안값. 대화 기록(RDS)은 #109 배포 뒤부터 쌓인다. 질문·답은 개인정보를 가린 글이다. 어떤 가드레일 정책에 걸렸는지는 로그 검색(OpenSearch)에서 본다.",
    )
    return sheet("d", "D · 에이전트", head,
                 [[(k_turns, 6), (k_users, 6), (k_p95, 6), (k_fail, 6), (k_sig, 6), (k_cost, 6)],
                  [(k_block, 12), (k_guard, 12), (k_gp95, 12)],
                  [(daily, 20), (cost, 16)], [(domains, 12), (problems, 12), (signals, 12)], [(tools, 36)],
                  [(turns, 36)]],
                 [4, 4, 8, 8, 7, 14])


def e_model() -> dict:
    s = "score"
    def cards(it: str) -> list[tuple[dict, int]]:
        name = it.upper().replace("X", "x")  # NOx·SOx
        return [
            (kpi(f"e-k-rec-{it}", f"{name} 재현율", num(f"e-k-rec-{it}-v", s, f"recall_{it}", fmt="pct", places=1),
                 sub="입력 가능 행 기준 · 잡음 / 실제 진입 · 목표(안) ≥ 60%"), 8),
            (kpi(f"e-k-pre-{it}", f"{name} 정밀도",
                 num(f"e-k-pre-{it}-v", s, f"precision_{it}", fmt="pct", places=1),
                 sub="잡음 / 경고 · 목표(안) ≥ 20%"), 7),
            (kpi(f"e-k-fp-{it}", f"{name} 회차당 헛경보", num(f"e-k-fp-{it}-v", s, f"fp_per_run_{it}", places=1),
                 sub="목표(안) ≤ 20"), 7),
            (kpi(f"e-k-cov-{it}", f"{name} 모델이 본 진입 비율",
                 num(f"e-k-cov-{it}-v", "coverage", f"seen_ratio_{it}", fmt="pct", places=0),
                 sub="참고 · 나머지는 상태 이상·이력 부족"), 7),
            (kpi(f"e-k-all-{it}", f"{name} 전체 진입 대비 탐지율",
                 num(f"e-k-all-{it}-v", "coverage", f"caught_all_{it}", fmt="pct", places=1),
                 sub="참고 · 모델이 못 본 진입까지 분모 · 모델 필터와 무관"), 7),
        ]

    def ai_cards() -> list[tuple[dict, int]]:
        out = []
        for it in ITEMS:
            name = it.upper().replace("X", "x")
            out += [
                (kpi(f"e-k-ai-{it}", f"{name} AI 사전 예측 (채점됨)",
                     num(f"e-k-ai-{it}-v", "cases", f"ai_alerts_{it}"),
                     sub="판정에 나간 AI 사전 예측 경고(규칙 model_entry) · 규칙 v2부터"), 9),
                (kpi(f"e-k-aihit-{it}", f"{name} AI 사전 예측 적중률",
                     num(f"e-k-aihit-{it}-v", "cases", f"ai_hit_{it}", fmt="pct", places=1),
                     sub="그중 60분 안에 실제 90% 진입 · 모델 필터와 무관"), 9),
            ]
        return out

    summary = table(
        "e-summary", "항목별 채점 (기간 합계)",
        [dim("e-sum-item", s, "item"), dim("e-sum-model", s, "model_id")],
        [num("e-sum-recall", s, "recall", fmt="pct", places=1),
         num("e-sum-precision", s, "precision", fmt="pct", places=1),
         num("e-sum-fprun", s, "fp_per_run", places=1),
         num("e-sum-pos", s, "positives"), num("e-sum-tp", s, "tp"), num("e-sum-fn", s, "fn"),
         num("e-sum-alert", s, "alerts"), num("e-sum-fp", s, "fp"), num("e-sum-unscored", s, "unscored")],
        {"e-sum-item": "항목", "e-sum-model": "모델", "e-sum-recall": "재현율", "e-sum-precision": "정밀도", "e-sum-fprun": "회차당 헛경보",
         "e-sum-pos": "실제 진입", "e-sum-tp": "잡음", "e-sum-fn": "놓침", "e-sum-alert": "경고",
         "e-sum-fp": "헛경보", "e-sum-unscored": "채점 불가"},
        sub=("분류 슬롯만, 모델별. 재현율 = 잡음 / 실제 진입(잡음+놓침), 정밀도 = 잡음 / 경고(잡음+헛경보). "
             "실제 진입이 없으면 재현율은 빈 칸"),
    )
    per_run = table(
        "e-runs", "회차별 채점",
        [dim("e-run-at", s, "measured_at", date="MINUTE"), dim("e-run-slot", s, "slot"),
         dim("e-run-model", s, "model_id")],
        [num("e-run-pos", s, "positives"), num("e-run-tp", s, "tp"), num("e-run-fn", s, "fn"),
         num("e-run-alert", s, "alerts"), num("e-run-fp", s, "fp"), num("e-run-tn", s, "tn"),
         num("e-run-unscored", s, "unscored"), num("e-run-recall", s, "recall", fmt="pct", places=1),
         num("e-run-precision", s, "precision", fmt="pct", places=1)],
        {"e-run-at": "기준 시각", "e-run-slot": "슬롯", "e-run-model": "모델", "e-run-pos": "실제 진입",
         "e-run-tp": "잡음", "e-run-fn": "놓침", "e-run-alert": "경고", "e-run-fp": "헛경보", "e-run-tn": "정상 판단",
         "e-run-unscored": "채점 불가", "e-run-recall": "재현율", "e-run-precision": "정밀도"},
        sort=("e-run-at", "DESC"),
        sub="실제 진입 = 모델이 본 굴뚝 중 60분 안에 90% 진입(잡음+놓침). 모델 밖(상태 이상·이력 부족) 진입은 아래 그래프",
    )
    reg = table(
        "e-reg", "회귀 슬롯 채점 (60분 뒤 비율 예측, 기간 합계)",
        [dim("e-reg-slot", s, "slot"), dim("e-reg-model", s, "model_id")],
        [num("e-reg-n", s, "reg_n"), num("e-reg-mae", s, "reg_mae", places=2),
         num("e-reg-naive", s, "reg_naive_mae", places=2), num("e-reg-gain", s, "reg_gain", fmt="pct", places=1),
         num("e-reg-rmse", s, "reg_rmse", places=2), num("e-reg-bias", s, "reg_bias", places=2),
         num("e-reg-pos", s, "reg_entry_pos"), num("e-reg-tp", s, "reg_entry_tp"), num("e-reg-fp", s, "reg_entry_fp"),
         num("e-reg-recall", s, "reg_entry_recall", fmt="pct", places=1),
         num("e-reg-precision", s, "reg_entry_precision", fmt="pct", places=1),
         num("e-reg-lbl-recall", s, "reg_lbl_recall", fmt="pct", places=1)],
        {"e-reg-slot": "슬롯", "e-reg-model": "모델", "e-reg-n": "채점 행", "e-reg-mae": "MAE (%p)",
         "e-reg-naive": "기준선 MAE", "e-reg-gain": "기준선 대비 개선", "e-reg-rmse": "RMSE", "e-reg-bias": "편향",
         "e-reg-pos": "실제 진입", "e-reg-tp": "잡음", "e-reg-fp": "헛경보", "e-reg-recall": "진입 재현율",
         "e-reg-precision": "진입 정밀도", "e-reg-lbl-recall": "(보조) 분류 라벨 기준 재현율"},
        sort=("e-reg-slot", "ASC"),
        sub=("기준선 = '60분 뒤에도 지금 비율 그대로'. 개선이 0% 이하면 모델이 쓸모없다. 편향 > 0이면 높게 예측. "
             "진입 칸은 지금 90% 미만인 행에서 예측 ≥ 90을 경고, +60분 실제 ≥ 90을 진입으로 본 값. "
             "(보조)는 분류 라벨(+30 또는 +60분 ≥ 90) 기준. *_reg = 직접, *_delta_reg = 변화량, "
             "판정 행에는 rules.json primary_reg 슬롯만"),
    )
    trend = line("e-trend", "날짜별 재현율", dim("e-tr-date", s, "measured_date", date="DAY"),
                 [num("e-tr-recall", s, "recall", fmt="pct", places=0)], color=dim("e-tr-item", s, "item"),
                 target=(0.6, "목표(안) 60%"))
    coverage = bar(
        "e-coverage", "실제 진입 중 모델이 본 것", dim("e-cov-reason", "coverage", "reason"),
        [num("e-cov-n", "coverage", "n_entered")], color=dim("e-cov-item", "coverage", "item"), horizontal=True,
        sub="60분 안에 90%에 들어간 굴뚝을 이유별로. 상태 이상·이력 부족은 모델에 보내지 않는다",
    )
    c = "cases"
    cases = rows(
        "e-cases", "사례 (잡음·놓침·헛경보·못 봄)",
        [raw("e-c-at", c, "measured_at"), raw("e-c-type", c, "case_type"), raw("e-c-item", c, "item"),
         raw("e-c-fac", c, "facility"), raw("e-c-no", c, "stack_no"), raw("e-c-rule", c, "rule"),
         raw("e-c-now", c, "ratio_pct"), raw("e-c-prob", c, "entry_prob_60m"),
         raw("e-c-30", c, "actual_ratio_30m"), raw("e-c-60", c, "actual_ratio_60m"), raw("e-c-model", c, "model_id")],
        {"e-c-at": "기준 시각", "e-c-type": "결과", "e-c-item": "항목", "e-c-fac": "사업장", "e-c-no": "굴뚝",
         "e-c-rule": "규칙", "e-c-now": "기준 시각 %", "e-c-prob": "진입 확률", "e-c-30": "+30분 %",
         "e-c-60": "+60분 %", "e-c-model": "모델"},
        sort=("e-c-at", "DESC"),
    )
    head = header(
        "E", "판정·AI 경고·MLOps",
        "판정 규칙과 예측 모델(60분 안에 배출 허용 기준 90% 진입)을 만들고 학습·배포한다. 최종 판정은 규칙 파일이 한다",
        "규칙과 모델을 같은 조건에서 정직하게 비교한다",
        [("재현율", "실제로 60분 안에 진입한 굴뚝 중 미리 경고한 비율 (+30·+60분 칸 중 하나라도 ≥ 90%)", "(안) ≥ 60%"),
         ("정밀도", "경고 중 실제로 진입한 비율", "(안) ≥ 20%"),
         ("회차당 헛경보", "30분 회차 하나에 울린 틀린 경고 수", "(안) ≤ 20")],
        data="추론 판정·예측·채점(RDS ml.* 뷰, 추론은 30분마다 :20·:50) → Quick 30분마다. 채점은 +60분 값이 들어온 뒤라 약 1시간 늦다",
        note="(안)은 E가 확정하기 전 제안값. 답지(+30·+60분 값)가 아직 없는 행은 채점 불가로 따로 센다. KPI 카드는 윗줄 NOx, 아랫줄 SOx, 셋째 줄은 판정 규칙 v2(2026-12-07~)의 AI 사전 예측(경고 단계 중 rule = model_entry). SOx는 진입이 드물어 한두 건에도 크게 흔들린다.",
    )
    layout = [cards("nox"), cards("sox"), ai_cards(), [(summary, 36)], [(per_run, 24), (trend, 12)],
              [(reg, 36)], [(coverage, 36)], [(cases, 36)]]
    out = sheet("e", "E · 모델", head, layout, [4, 4, 4, 6, 10, 7, 7, 12])
    # 분류 시각화는 분류 슬롯만, 회귀 표는 회귀 슬롯만 보이고(고정), 모델은 분류·회귀 드롭다운으로 따로 고른다.
    # 모델 교체 전후가 합산되지 않게 골라 보기 위함(#106 E 리뷰). 커버리지·사례는 다른 데이터셋이라 걸지 않는다
    scored = [visual_id(v) for line_items in layout for v, _ in line_items
              if any(f.get("Column", {}).get("DataSetIdentifier") == s for f in _fields(v))]
    reg_ids = [visual_id(reg)]
    clf_ids = [i for i in scored if i not in reg_ids]
    clf_slots = sorted(sl for sl in SLOT_NAMES if sl.endswith("_clf"))
    reg_slots = sorted(sl for sl in SLOT_NAMES if sl.endswith("_reg"))

    def group(gid: str, flt: dict, ids: list[str]) -> dict:
        return {"FilterGroupId": gid, "CrossDataset": "SINGLE_DATASET", "Status": "ENABLED",
                "Filters": [{"CategoryFilter": flt}],
                "ScopeConfiguration": {"SelectedSheets": {"SheetVisualScopingConfigurations": [
                    {"SheetId": "e", "Scope": "SELECTED_VISUALS", "VisualIds": ids}]}}}

    def fixed(fid: str, values: list[str]) -> dict:
        return {"FilterId": fid, "Column": _col(s, "slot"), "Configuration": {"FilterListConfiguration": {
            "MatchOperator": "CONTAINS", "CategoryValues": values}}}

    clf_labels = [v for k, v in OPERATING_MODELS.items() if k.endswith("-C")]
    reg_labels = [v for k, v in OPERATING_MODELS.items() if k.endswith("-R")]

    def pick(fid: str, col: str, labels: list[str]) -> dict:
        # 기본값 = 운영 모델 전부. 지난 모델 행(빈 값)은 들어가지 않는다
        return {"FilterId": fid, "Column": _col(s, col), "Configuration": {"FilterListConfiguration": {
            "MatchOperator": "CONTAINS", "CategoryValues": labels}}}

    E_FILTER_GROUPS[:] = [
        group("e-clf-slots-group", fixed("e-clf-slots", clf_slots), clf_ids),
        group("e-reg-slots-group", fixed("e-reg-slots", reg_slots), reg_ids),
        group("e-clf-model-group", pick("e-clf-model-filter", "clf_model", clf_labels), clf_ids),
        group("e-reg-model-group", pick("e-reg-model-filter", "reg_model", reg_labels), reg_ids),
    ]
    out["FilterControls"] = [
        {"Dropdown": {"FilterControlId": "e-clf-model-ctrl", "Title": "분류 모델 (-C) · KPI·채점 표·추세",
                      "SourceFilterId": "e-clf-model-filter", "Type": "MULTI_SELECT"}},
        {"Dropdown": {"FilterControlId": "e-reg-model-ctrl", "Title": "회귀 모델 (-R) · 회귀 표",
                      "SourceFilterId": "e-reg-model-filter", "Type": "MULTI_SELECT"}},
    ]
    out["SheetControlLayouts"] = [{"Configuration": {"GridLayout": {"Elements": [
        {"ElementId": "e-clf-model-ctrl", "ElementType": "FILTER_CONTROL", "ColumnSpan": 2, "RowSpan": 1},
        {"ElementId": "e-reg-model-ctrl", "ElementType": "FILTER_CONTROL", "ColumnSpan": 2, "RowSpan": 1}]}}}]
    return out


def b_smoke_live() -> dict:
    s, e = "smoke", "smokeev"
    k_eff = kpi("bs-k-eff", "송출 효율", num("bs-k-eff-v", s, "broadcast_eff", fmt="pct", places=1),
                sub="송출 시간 중 시청자가 있던 비율 · 목표 (안) ≥ 80%")
    per_cam = table(
        "bs-cam", "카메라별 (기간 합계)",
        [dim("bs-c-cam", s, "camera_name")],
        [num("bs-c-an", s, "analysis_h", places=1), num("bs-c-ev", s, "events_confirmed"),
         num("bs-c-area", s, "max_area", agg="MAX", places=2), num("bs-c-bh", s, "broadcast_h", places=1),
         num("bs-c-eff", s, "broadcast_eff", fmt="pct", places=1), num("bs-c-vh", s, "viewer_h", places=1),
         num("bs-c-peak", s, "peak_views", agg="MAX")],
        {"bs-c-cam": "카메라", "bs-c-an": "분석(시간)", "bs-c-ev": "경보", "bs-c-area": "최대 면적(%)",
         "bs-c-bh": "송출(시간)", "bs-c-eff": "송출 효율", "bs-c-vh": "시청(시간)", "bs-c-peak": "최대 동시 시청"},
        sub="면적은 화면 대비 %라 배출 농도·법정 기준과 무관하다(연구 시연, 수증기에도 반응)",
    )
    ev_day = bar("bs-ev", "날짜별 경보 수", dim("bs-ev-d", s, "live_date", date="DAY"),
                 [num("bs-ev-n", s, "events_confirmed")], color=dim("bs-ev-c", s, "camera_name"))
    eff_day = line("bs-eff", "날짜별 송출 효율", dim("bs-eff-d", s, "live_date", date="DAY"),
                   [num("bs-eff-v", s, "broadcast_eff", fmt="pct", places=1)], target=(0.8, "목표 (안) 80%"))
    views = line("bs-views", "동시 시청 (5분 최대)", dim("bs-v-t", "smoke5m", "bucket_at", date="MINUTE"),
                 [num("bs-v-max", "smoke5m", "views_max", agg="MAX")], color=dim("bs-v-c", "smoke5m", "camera"),
                 sub="IVS 지표(사람별 기록 없음). 0이면 그 칸엔 보는 사람이 없었다")
    recent = rows(
        "bs-recent", "경보 목록",
        [raw("bs-r-at", e, "confirmed_at"), raw("bs-r-cam", e, "camera"), raw("bs-r-dur", e, "duration_s"),
         raw("bs-r-a0", e, "area_at_confirm"), raw("bs-r-max", e, "max_area"), raw("bs-r-by", e, "ended_by")],
        {"bs-r-at": "확정 시각", "bs-r-cam": "카메라", "bs-r-dur": "지속(초)", "bs-r-a0": "확정 때 면적(%)",
         "bs-r-max": "최대 면적(%)", "bs-r-by": "끝난 이유"},
        sort=("bs-r-at", "DESC"), sub="끝난 이유: off 연기 사라짐 · gap 영상 끊김 · stopped 작업자 멈춤",
    )
    head = header(
        "B", "연기 라이브 (CCTV)",
        "네덜란드 IJmuiden Tata Steel 제철소를 비추는 FrisseWind 공개 라이브를 카메라 3대로 받아 YOLO로 연기 영역을 찾고, "
        "보는 사람이 있을 때만 IVS로 송출한다(spec 105·022)",
        "놓친 데이터는 다시 못 받는다 — 실시간 영상에서도 연기를 놓치지 않고, 필요한 만큼만 송출한다",
        [("송출 효율", "IVS로 송출한 시간 중 그 1분에 시청자가 1명 이상이던 시간의 비율", "(안) ≥ 80%")],
        data="S3 기록 버킷 smoke-live/(경보·분석 기록) + CloudWatch IVS 지표(송출·동시 시청, 1분) → 수집 Lambda tms-ops-collect 매일 10:00(어제 하루치) → Quick 11:00 반영. 오늘 것은 내일 보인다. 지금 보는 사람 수는 사이트 CCTV 탭(2초마다)",
        note="동시 시청은 IVS 재생 세션 수라 같은 사람이 탭·기기를 여러 개 열면 그만큼 센다. IVS 1분 지표는 15일 보관이라 그보다 오래된 날은 다시 만들 수 없다(경보는 가능).",
    )
    return sheet("bs", "B · 연기 라이브", head,
                 [[(k_eff, 9), (per_cam, 27)], [(ev_day, 18), (eff_day, 18)], [(views, 36)], [(recent, 36)]],
                 [6, 8, 8, 10])


E_FILTER_GROUPS: list[dict] = []  # e_model()이 채운다
# 추론 슬롯 이름(services/tms-inference/common.py SLOTS와 같다). 분류 = *_clf, 회귀 = *_reg
SLOT_NAMES = ("nox_clf", "sox_clf", "nox_reg", "sox_reg", "nox_delta_reg", "sox_delta_reg")


def _fields(v: dict) -> list[dict]:
    """시각화 안의 모든 칸(측정·차원). 칸에는 Column이 있다."""
    found: list[dict] = []

    def walk(o):
        if isinstance(o, dict):
            if "FieldId" in o and "Column" in o:
                found.append(o)
            for x in o.values():
                walk(x)
        elif isinstance(o, list):
            for x in o:
                walk(x)
        else:
            return

    walk(v)
    return found


def definition() -> dict:
    return {
        "DataSetIdentifierDeclarations": [
            {"Identifier": ident, "DataSetArn": f"arn:aws:quicksight:{REGION}:{ACCOUNT}:dataset/{ds_id}"}
            for ident, (ds_id, _) in DATASETS.items()
        ],
        "Sheets": [a_platform(), b_collect(), b_smoke_live(), c_contract(), d_agent(), e_model()],
        "FilterGroups": E_FILTER_GROUPS,
        "CalculatedFields": [{"DataSetIdentifier": ds, "Name": name, "Expression": expr} for ds, name, expr in CALCS],
        "AnalysisDefaults": {"DefaultNewSheetConfiguration": {
            "InteractiveLayoutConfiguration": {"Grid": {"CanvasSizeOptions": {
                "ScreenCanvasSizeOptions": {"ResizeOption": "RESPONSIVE"}}}},
            "SheetContentType": "INTERACTIVE",
        }},
    }


# 테마: 탭 배경·강조색·차트 색 순서. 색 순서는 색약에서도 구분되게 검사한 팔레트(파랑·주황·청록·노랑·분홍·초록·보라·빨강)
THEME_ID = "tms-ops"
THEME = {
    "DataColorPalette": {
        "Colors": ["#257DE0", "#F47230", "#00B894", "#F2A600", "#EE7FAC", "#008A17", "#6A4CE2", "#EC4647"],
        "EmptyFillColor": "#EEF1F4",
        "MinMaxGradient": ["#D6E6FA", "#1F5FAE"],
    },
    "UIColorPalette": {
        "PrimaryForeground": "#1B1F24", "PrimaryBackground": "#FFFFFF",
        "SecondaryForeground": "#5D6670", "SecondaryBackground": "#F3F5F8",
        "Accent": "#1F6FD1", "AccentForeground": "#FFFFFF",
        "Danger": RED, "DangerForeground": "#FFFFFF",
        "Warning": AMBER, "WarningForeground": "#FFFFFF",
        "Success": GREEN, "SuccessForeground": "#FFFFFF",
        "Dimension": "#5D6670", "DimensionForeground": "#FFFFFF",
        "Measure": "#1F6FD1", "MeasureForeground": "#FFFFFF",
    },
    "Sheet": {"Tile": {"Border": {"Show": False}},
              "TileLayout": {"Gutter": {"Show": True}, "Margin": {"Show": True}}},
}


if __name__ == "__main__":
    print(json.dumps(definition(), ensure_ascii=False, indent=2))
