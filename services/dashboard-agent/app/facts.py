"""사실 묶음(2026-12-08): 도구 결과(ToolResult) → 모델이 답을 쓰고 대화 기록이 기억할 '값·시각·코드가 정한 표시'.

설계(specs/d-analytics/326-agent-orchestration/tool-redesign-draft.md I절):
- 실행(조회)과 답 쓰기 사이에 둔다. 조회는 칸을 돌려주고, 이 묶음이 그 칸을 모델이 읽기 좋게 정리한다.
- 문장(render)은 넣지 않는다. render는 답 쓰기가 숫자 대조에 실패했을 때 되돌릴 코드 문장으로 남는다.
- 코드가 정한 표시(notices: '판단 보류는 예측하지 않음' 같은 안내)는 '반드시 전할 것'으로 그대로 넣는다(모델이 바꾸면 안 되는 말).
- 칸 이름은 columns의 사람 말 라벨(단위 포함)로 바꾼다. columns에 없는 내부 칸(stack_key·site_id 등)은 넣지 않는다.
- 법령 검색·용어 설명은 이미 정해진 글(요약·정해 둔 문장)이 사실이다. 출처 목록과 함께 넣는다.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.tools.core import ToolResult, grade_of

MAX_ROWS = 10
_TEXT_TOOLS = ("search_law", "explain")
_SKIP_SUMMARY = {"text", "model", "tokens_in", "tokens_out", "retrieved", "guarded", "fixed", "source"}  # 글·기록용 칸


# 핵심 값(summary) 칸의 사람 말(자주 쓰는 것만, 없는 칸은 코드 이름 그대로). 숫자 대조는 값으로 하므로 이름만 바꾼다
SUMMARY_LABELS = {
    "value": "측정값(ppm)", "limit_value": "허용기준(ppm)", "ratio_pct": "기준 대비(%)", "at": "측정 시각", "max_ratio_pct": "최고 기준 대비(%)",
    "max_at": "최고 시각", "first_at": "처음 시각", "last_at": "마지막 시각", "peak_ratio_pct": "최고 기준 대비(%)", "peak_at": "최고 시각",
    "before_pct": "전(%)", "after_pct": "후(%)", "now_pct": "지금(%)", "top_pct": "1위 값(%)", "top_at": "1위 시각",
    "prob_pct": "60분 안 위험 진입 점수(%, 모델 참고)", "pred_pct": "60분 뒤 예측 비율(%, 모델)", "threshold_pct": "AI 기준 점수(%)", "near_pct": "근접 기준(%)",
    "rate_pct": "비율(%)", "rate_all_pct": "전체 비율(%)", "minutes_ago": "몇 분 전",
    "n_stacks": "굴뚝 수", "n_sites": "사업장 수", "n_matched": "조건에 맞는 굴뚝 수", "n_listed": "표에 넣은 수", "n_rows": "행 수", "n_ok": "정상 칸 수",
    "n_used": "계산에 쓴 칸 수", "n_excluded": "뺀 칸 수(상태 이상)", "n_missing": "값 없는 칸 수", "n_empty": "값 없는 칸 수", "n_slots": "칸 수",
    "n_valid": "유효 칸 수", "n_events": "횟수", "n_days": "일 수", "n_reporting": "수신 굴뚝 수", "n_same": "같은 값 수", "n_hold": "판단 보류 수",
    "n": "판정 수", "n_alert": "실측 주의 이상 수", "n_prob": "진입 점수 기준 이상 수(모델 참고)", "n_ai_warn": "AI 사전 예측 수", "n_previous": "이전 예측 수",
    "n_already_risk": "이미 위험 이상(실측) 수",
    "n_alert_sites": "주의 이상 사업장 수(경고 배지)", "n_no_value_sites": "지금 값 없는 사업장 수", "n_초과": "초과 사업장 수", "n_위험": "위험 사업장 수",
    "n_경고": "경고 사업장 수", "n_주의": "주의 사업장 수", "n_ai_sites": "AI 사전 예측 사업장 수", "n_alert_or_ai_sites": "주의 이상 또는 AI 사전 예측 사업장 수",
    "ai_at": "AI 판정 시각", "min_delta_pp": "상승 기준(%p)", "rules_version": "판정 규칙 판", "view": "보기", "stale": "판정 늦음",
    "measure": "집계", "metric": "기준", "direction": "정렬", "top_n": "개수", "unit": "단위", "threshold": "기준(%)", "hours": "시간", "grade": "단계",
}


def _val(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str) and len(v) >= 16 and v[4] == "-" and v[10] == "T":  # to_dict가 바꾼 ISO 시각('2026-11-12T09:00')
        try:
            return datetime.fromisoformat(v).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return v
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, (list, tuple)):
        return [_val(x) for x in v]
    if isinstance(v, dict):
        return {k: _val(x) for k, x in v.items()}
    return v


def _label(c: dict) -> str:
    return f"{c['label']}({c['unit']})" if c.get("unit") and c["unit"] not in c["label"] else str(c["label"])


def facts(res: ToolResult | dict, max_rows: int = MAX_ROWS) -> dict[str, Any]:
    """도구 결과 하나 → 사실 묶음(dict). 값이 없는 칸은 넣지 않는다(0과 '없음'을 섞지 않게 None은 '값 없음'으로)."""
    r = res.to_dict() if isinstance(res, ToolResult) else dict(res)
    meta, summary = r.get("meta") or {}, r.get("summary") or {}
    out: dict[str, Any] = {"도구": r.get("tool"), "상태": r.get("status"), "제목": r.get("title") or ""}
    basis = {k: _val(v) for k, v in (("물질", meta.get("item")), ("기간", meta.get("period_label")), ("자료 시각", meta.get("as_of"))) if v}
    if basis:
        out["기준"] = basis
    if r.get("tool") in _TEXT_TOOLS and summary.get("text"):
        out["정해진 글"] = str(summary["text"])  # 법령 요약(근거 대조를 거친 것)·용어 뜻(정해 둔 문장)
    nums = {SUMMARY_LABELS.get(k, k): _val(v) for k, v in summary.items() if k not in _SKIP_SUMMARY and not isinstance(v, (dict, list)) and v is not None}
    ratio = summary.get("ratio_pct")
    if isinstance(ratio, (int, float)) and "grade" not in summary:  # 단계는 코드가 정한다(지금은 render 문장 속 '기준 이내'로만 있었다)
        nums["단계"] = grade_of(ratio)
    if nums:
        out["핵심 값"] = nums
    cols = [c for c in (r.get("columns") or []) if c.get("key")]
    rows = r.get("rows") or []
    if cols and rows:
        out["행"] = [{_label(c): ("값 없음" if row[c["key"]] is None else _val(row[c["key"]])) for c in cols if c["key"] in row} for row in rows[:max_rows]]  # 없는 칸은 빼고, 있는데 비었으면 '값 없음'
        out["행 수"] = len(rows)
        if len(rows) > max_rows:
            out["잘림"] = f"앞 {max_rows}행만 넣었다(전체 {len(rows)}행)"
    if r.get("notices"):
        out["반드시 전할 것"] = [str(n) for n in r["notices"]]
    if r.get("needs"):
        out["되물음"] = {k: _val(v) for k, v in r["needs"].items() if k in ("slot", "message", "options")}
    return out


def _cell(v: Any) -> str:
    """마크다운 표 칸: 칸 나눔(|)·줄바꿈이 표를 깨지 않게."""
    return str(v).replace("|", "/").replace("\n", " ")


def facts_text(res: ToolResult | dict, max_rows: int = MAX_ROWS, max_chars: int = 3000) -> str:
    """사실 묶음을 모델·기록에 넣을 짧은 글로(키: 값 줄). 길면 자른다(자른 표시를 남긴다)."""
    f = facts(res, max_rows)
    lines = [f"[{f['도구']}] {f['제목']} (상태 {f['상태']})".strip()]
    for k in ("기준", "핵심 값"):
        if k in f:
            lines.append(f"{k}: " + ", ".join(f"{a}={b}" for a, b in f[k].items()))
    if "정해진 글" in f:
        lines.append("정해진 글: " + f["정해진 글"])
    rows = f.get("행", [])
    if rows:  # 12-08: 행은 마크다운 표로(칸 이름을 한 번만 써 짧고, 모델이 표를 표로 읽는다)
        heads = list(dict.fromkeys(k for row in rows for k in row))
        lines += ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
        lines += ["| " + " | ".join(_cell(row.get(h, "")) for h in heads) + " |" for row in rows]
    if "잘림" in f:
        lines.append(f["잘림"])
    for n in f.get("반드시 전할 것", []):
        lines.append("반드시 전할 것: " + n)
    if "되물음" in f:
        lines.append("되물음: " + str(f["되물음"].get("message") or ""))
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[: max_chars - 20] + "\n…(길어서 자름)"


BRIEF_ROWS = 3


def brief(res: ToolResult | dict, table_no: int | None) -> str:
    """답 쓰기 모델이 받는 요약판(12-08 확정): 기준·핵심 값·위 3행·표 안내. 전체 표는 화면(ToolTable)이 그리고 모델은 표를 받지 않는다.
    '반드시 전할 것'은 넣지 않는다 — 시스템이 답 끝에 그대로 붙인다(모델이 바꿔 말하지 않게)."""
    f = facts(res, max_rows=BRIEF_ROWS)
    lines = [f"[{f['도구']}] {f['제목']} (상태 {f['상태']})".strip()]
    for k in ("기준", "핵심 값"):
        if k in f:
            lines.append(f"{k}: " + ", ".join(f"{a}={b}" for a, b in f[k].items()))
    if "정해진 글" in f:
        lines.append("정해진 글: " + f["정해진 글"])
    rows = f.get("행", [])
    if rows:
        heads = list(dict.fromkeys(k for row in rows for k in row))
        lines.append(f"위 {len(rows)}행:")
        lines += ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
        lines += ["| " + " | ".join(_cell(row.get(h, "")) for h in heads) + " |" for row in rows]
    if table_no is not None:
        n = f.get("행 수", len(rows))
        cols = [_label(c) for c in ((res.to_dict() if isinstance(res, ToolResult) else res).get("columns") or [])]
        lines.append(f"표 {table_no}: 화면에 전체 {n}행이 표로 나간다(칸: {', '.join(cols)}).")
    return "\n".join(lines)
