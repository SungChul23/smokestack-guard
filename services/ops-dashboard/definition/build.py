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
    "agent": ("ops-agent", {
        "activity_date": "DATETIME", "event": "STRING", "n": "INTEGER", "n_blocked": "INTEGER", "n_error": "INTEGER",
        "latency_ms_avg": "DECIMAL", "latency_ms_p95": "DECIMAL", "dt": "STRING",
    }),
    "cost": ("ops-cost", {"cost_date": "DATETIME", "service": "STRING", "cost_usd": "DECIMAL", "dt": "STRING"}),
    "sfn": ("ops-sfn", {
        "run_date": "DATETIME", "state_machine": "STRING", "execution_name": "STRING", "status": "STRING",
        "started_at": "STRING", "stopped_at": "STRING", "duration_s": "DECIMAL", "error": "STRING", "dt": "STRING",
    }),
}

# 계산 필드: (데이터셋, 이름, 식). 집계 식(sum 등)은 차트에서 다시 집계하지 않는다(AGGREGATED_CALCS).
# 기간 지표는 합계로 계산한다(날짜별 비율을 평균내지 않는다). 분모가 0이면 빈 값(nullIf).
ITEMS = ("nox", "sox")  # E KPI 카드는 항목마다 한 줄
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
    # E (KPI는 NOx, 표는 항목별)
    ("score", "positives", "sum({tp}) + sum({fn})"),  # 모델이 본 실제 진입 = 재현율 분모
    ("score", "alerts", "sum({tp}) + sum({fp})"),  # 경고 = 정밀도 분모
    ("score", "recall", "sum({tp}) / nullIf(sum({tp}) + sum({fn}), 0)"),
    ("score", "precision", "sum({tp}) / nullIf(sum({tp}) + sum({fp}), 0)"),
    ("score", "fp_per_run", "sum({fp}) / nullIf(distinct_count({measured_at}), 0)"),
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
    )],
]
CALC_EXPR = {name: expr for _, name, expr in CALCS}
AGGREGATED_CALCS = {name for _, name, expr in CALCS if re.match(r"^(sum|max|count|distinct|avg)", expr, re.IGNORECASE)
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


def dim(fid: str, ds: str, name: str, date: str | None = None) -> dict:
    """차원(묶는 칸). date를 주면 날짜 단위(DAY·MINUTE 등)로 묶는다."""
    if date:
        return {"DateDimensionField": {"FieldId": fid, "Column": _col(ds, name), "DateGranularity": date}}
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
    return {"BarChartVisual": {"VisualId": vid, **_title(title, sub), "ChartConfiguration": {
        "FieldWells": {"BarChartAggregatedFieldWells": wells},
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
    if target:
        cfg["ReferenceLines"] = _target_line(*target)
    return {"LineChartVisual": {"VisualId": vid, **_title(title, sub), "ChartConfiguration": cfg}}


def visual_id(v: dict) -> str:
    return next(iter(v.values()))["VisualId"]


# ── 시트 ──────────────────────────────────────────────────────────────────────────────

OUTAGES = Path(__file__).resolve().parents[2] / "ops-collect" / "source_outages.json"
HEADER_ROWS = 6


def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def header(code: str, title: str, job: str, mission: str, kpis: list[tuple[str, str, str]],
           note: str | None = None) -> str:
    """역할 머리말: 하는 일, 한 줄 미션, KPI(이름 · 정의 · 목표). 목표에 (안)이 붙으면 담당이 확정하기 전 제안."""
    lines = [f'<block><inline font-size="20px"><b>{code} · {_esc(title)}</b></inline></block>',
             f"<block><b>하는 일</b>  {_esc(job)}</block>",
             f"<block><b>미션</b>  {_esc(mission)}</block>",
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
        note="상태 머신 기록은 매일 10시에 어제까지 들어온다(AWS 보관 90일).",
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
        note="실행 자체(상태 머신 tms-silver2-ktms)의 성공·소요는 A 탭에서 본다. 이 탭은 데이터가 약속을 지켰는지를 본다.",
    )
    return sheet("c", "C · 데이터 계약", head,
                 [[(k_check, 9), (k_build, 9), (k_dup, 9), (k_viol, 9)], [(by_day, 20), (by_kind, 16)], [(runs, 36)]],
                 [4, 9, 10])


def d_agent() -> dict:
    a = "agent"
    k_ask = kpi("d-k-ask", "질문 수", num("d-k-ask-v", a, "ask_n"))
    k_err = kpi("d-k-err", "답변 오류율", num("d-k-err-v", a, "ask_error_rate", fmt="pct", places=1),
                sub="목표(안) ≤ 2%")
    k_p95 = kpi("d-k-p95", "응답 시간 p95 (최대, ms)", num("d-k-p95-v", a, "ask_p95_max", places=0),
                sub="목표(안) ≤ 10,000ms")
    k_block = kpi("d-k-block", "차단", num("d-k-block-v", a, "n_blocked"), sub="가드레일·입력 검사")
    by_day = bar("d-day", "날짜별 활동", dim("d-day-date", a, "activity_date", date="DAY"),
                 [num("d-day-n", a, "n")], color=dim("d-day-ev", a, "event"))
    days = rows(
        "d-rows", "날짜·이벤트별",
        [raw("d-r-date", a, "activity_date"), raw("d-r-ev", a, "event"), raw("d-r-n", a, "n"),
         raw("d-r-block", a, "n_blocked"), raw("d-r-err", a, "n_error"), raw("d-r-avg", a, "latency_ms_avg"),
         raw("d-r-p95", a, "latency_ms_p95")],
        {"d-r-date": "날짜", "d-r-ev": "이벤트", "d-r-n": "건수", "d-r-block": "차단", "d-r-err": "오류",
         "d-r-avg": "평균(ms)", "d-r-p95": "p95(ms)"},
        sort=("d-r-date", "DESC"),
    )
    head = header(
        "D", "분석·화면·RAG",
        "관제 화면(대시보드)과 질문에 답하는 에이전트(챗봇, 법령·핸드북 근거 검색)를 만든다",
        "결과를 보이게, 설명되게 한다",
        [("답변 오류율", "에이전트 질문 중 오류로 끝난 비율", "(안) ≤ 2%"),
         ("응답 시간 p95", "질문 한 건 처리 시간의 날짜별 p95 중 최대", "(안) ≤ 10초"),
         ("질문 수·차단", "사용량과 가드레일 차단(참고)", "없음")],
        note="(안)은 D가 확정하기 전 제안값. 서버 로그 보관이 14일이라 그 이전 날은 기록이 없다. 챗봇 화면 자체는 D의 관제 화면에 있다.",
    )
    return sheet("d", "D · 에이전트", head,
                 [[(k_ask, 9), (k_err, 9), (k_p95, 9), (k_block, 9)], [(by_day, 36)], [(days, 36)]],
                 [4, 8, 9])


def e_model() -> dict:
    s = "score"
    def cards(it: str) -> list[tuple[dict, int]]:
        name = it.upper().replace("X", "x")  # NOx·SOx
        return [
            (kpi(f"e-k-rec-{it}", f"{name} 재현율", num(f"e-k-rec-{it}-v", s, f"recall_{it}", fmt="pct", places=1),
                 sub="잡음 / 실제 진입 · 목표(안) ≥ 70%"), 9),
            (kpi(f"e-k-pre-{it}", f"{name} 정밀도",
                 num(f"e-k-pre-{it}-v", s, f"precision_{it}", fmt="pct", places=1),
                 sub="잡음 / 경고 · 목표(안) ≥ 20%"), 9),
            (kpi(f"e-k-fp-{it}", f"{name} 회차당 헛경보", num(f"e-k-fp-{it}-v", s, f"fp_per_run_{it}", places=1),
                 sub="목표(안) ≤ 20"), 9),
            (kpi(f"e-k-cov-{it}", f"{name} 모델이 본 진입 비율",
                 num(f"e-k-cov-{it}-v", "coverage", f"seen_ratio_{it}", fmt="pct", places=0),
                 sub="참고 · 나머지는 상태 이상·이력 부족"), 9),
        ]

    summary = table(
        "e-summary", "항목별 채점 (기간 합계)",
        [dim("e-sum-item", s, "item")],
        [num("e-sum-recall", s, "recall", fmt="pct", places=1),
         num("e-sum-precision", s, "precision", fmt="pct", places=1),
         num("e-sum-fprun", s, "fp_per_run", places=1),
         num("e-sum-pos", s, "positives"), num("e-sum-tp", s, "tp"), num("e-sum-fn", s, "fn"),
         num("e-sum-alert", s, "alerts"), num("e-sum-fp", s, "fp"), num("e-sum-unscored", s, "unscored")],
        {"e-sum-item": "항목", "e-sum-recall": "재현율", "e-sum-precision": "정밀도", "e-sum-fprun": "회차당 헛경보",
         "e-sum-pos": "실제 진입", "e-sum-tp": "잡음", "e-sum-fn": "놓침", "e-sum-alert": "경고",
         "e-sum-fp": "헛경보", "e-sum-unscored": "채점 불가"},
        sub="재현율 = 잡음 / 실제 진입(잡음+놓침), 정밀도 = 잡음 / 경고(잡음+헛경보). 실제 진입이 없으면 재현율은 빈 칸",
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
    trend = line("e-trend", "날짜별 재현율", dim("e-tr-date", s, "measured_date", date="DAY"),
                 [num("e-tr-recall", s, "recall", fmt="pct", places=0)], color=dim("e-tr-item", s, "item"),
                 target=(0.7, "목표(안) 70%"))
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
        [("재현율", "실제로 60분 안에 진입한 굴뚝 중 미리 경고한 비율 (+30·+60분 칸 중 하나라도 ≥ 90%)", "(안) ≥ 70%"),
         ("정밀도", "경고 중 실제로 진입한 비율", "(안) ≥ 20%"),
         ("회차당 헛경보", "30분 회차 하나에 울린 틀린 경고 수", "(안) ≤ 20")],
        note="(안)은 E가 확정하기 전 제안값. 답지(+30·+60분 값)가 아직 없는 행은 채점 불가로 따로 센다. KPI 카드는 윗줄 NOx, 아랫줄 SOx. SOx는 진입이 드물어 한두 건에도 크게 흔들린다.",
    )
    return sheet("e", "E · 모델", head,
                 [cards("nox"), cards("sox"), [(summary, 36)], [(per_run, 24), (trend, 12)],
                  [(coverage, 36)], [(cases, 36)]],
                 [4, 4, 6, 10, 7, 12])


def definition() -> dict:
    return {
        "DataSetIdentifierDeclarations": [
            {"Identifier": ident, "DataSetArn": f"arn:aws:quicksight:{REGION}:{ACCOUNT}:dataset/{ds_id}"}
            for ident, (ds_id, _) in DATASETS.items()
        ],
        "Sheets": [a_platform(), b_collect(), c_contract(), d_agent(), e_model()],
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
