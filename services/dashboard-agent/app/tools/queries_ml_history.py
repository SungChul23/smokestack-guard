"""AI 판정 이력·예측 대 실측(12-09, 체크리스트 A-3·A-4 일부). ml.decision은 30분마다 쌓인다(지금까지는 최신 판정만 읽었다).

- history: 굴뚝·물질마다 기간 안 판정 흐름 — 지금 단계와 언제부터, 기간 중 '주의 이상'·'AI 사전 예측'이 몇 번 시작됐나, 마지막으로 바뀐 때(전 → 후).
  '경고가 언제 시작됐어?', '얼마나 이어지고 있어?', '방금 경고가 사라진 이유', '이번 달 같은 경고가 몇 번', '지난번보다 위험해진 거야?'
- check: 판정마다 그 뒤 60분 실측과 나란히 — AI 사전 예측(진입 예상) 여부 대 실제 60분 안 최고가 위험(90%) 이상이었나.
  판정 때 이미 90% 이상이면 진입 예측 대상이 아니라 빼고, 60분이 아직 지나지 않은 판정은 '결과 대기'로 센다. 빗나간 원인은 만들지 않는다.
  '아까 예측한 값과 실제값은 얼마나 달랐어?', '예측이 틀렸던 사례', '넘는다더니 왜 정상이야?'
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import (
    GRADES,
    ITEM_LABEL,
    ITEMS,
    Db,
    Meta,
    Period,
    Scope,
    ToolResult,
    col,
    grade_of,
)
from app.tools.ml_labels import AI_WARN_RULES, ALERT_STAGES, rule_ko

RISK = dict(GRADES)["위험"]
WINDOW = timedelta(minutes=60)
MAX_ROWS = 40
_BASIS = "AI 판정 기록(30분마다). 판정은 그 시각까지의 측정만 보고 60분 앞을 내다본 참고값입니다."


def _stacks(db: Db, scope: Scope) -> list[dict]:
    where, sp = scope.sql()
    return db.query(f"SELECT s.stack_key, s.stack_code, si.display_name FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}", sp)


def _rows(db: Db, keys: list[str], items: list[str], period: Period) -> list[dict]:
    return db.query("""SELECT measured_at, stack_key, item, stage, rule, ratio_pct, entry_prob_60m, pred_ratio_60m FROM ml.decision
                       WHERE stack_key = ANY(%s) AND item = ANY(%s) AND measured_at >= %s AND measured_at < %s ORDER BY stack_key, item, measured_at""",
                    [keys, items, period.start, period.end])


def _alert(r: dict) -> bool:
    return r["stage"] in ALERT_STAGES or r["rule"] in AI_WARN_RULES


def decision_history(db: Db, scope: Scope, item: str | None, period: Period) -> ToolResult:
    items = [item] if item in ITEMS else list(ITEMS)
    st = {s["stack_key"]: s for s in _stacks(db, scope)}
    rows = _rows(db, list(st), items, period)
    title = f"{scope.label} AI 판정 흐름"
    meta = Meta(item="·".join(ITEM_LABEL[i] for i in items), period_label=period.label, start=period.start, end=period.end, basis=_BASIS)
    if not rows:
        return ToolResult("decision_history", "empty", title=title, meta=meta, notices=[f"{period.label}에 AI 판정 기록이 없습니다."])
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["stack_key"], r["item"]), []).append(r)
    out = []
    for (key, it), rs in groups.items():
        last = rs[-1]
        since = last["measured_at"]  # 지금 단계가 이어진 첫 판정
        for r in reversed(rs[:-1]):
            if r["stage"] != last["stage"]:
                break
            since = r["measured_at"]
        starts = sum(1 for p, r in zip([None, *rs[:-1]], rs, strict=True) if _alert(r) and (p is None or not _alert(p)))  # 주의 이상·AI 사전 예측이 시작된 횟수
        ai = sum(1 for p, r in zip([None, *rs[:-1]], rs, strict=True) if r["rule"] in AI_WARN_RULES and (p is None or p["rule"] not in AI_WARN_RULES))
        change = next(((p, r) for p, r in zip(reversed(rs[:-1]), reversed(rs[1:]), strict=True) if p["stage"] != r["stage"]), None)
        s = st[key]
        out.append({"subject": f"{s['display_name']} 굴뚝 {s['stack_code']}", "stack_key": key, "item": ITEM_LABEL[it], "stage": last["stage"], "rule": rule_ko(last["rule"]),
                    "at": last["measured_at"], "since": since, "hours": round((last["measured_at"] - since).total_seconds() / 3600 + 0.5, 1),
                    "n_alert_starts": starts, "n_ai_starts": ai, "changed_at": change[1]["measured_at"] if change else None,
                    "changed": f"{change[0]['stage']} → {change[1]['stage']}" if change else "기간 내내 같음", "changed_rule": rule_ko(change[1]["rule"]) if change else ""})
    out.sort(key=lambda x: (-x["n_alert_starts"], x["subject"]))
    cols = [col("subject", "굴뚝"), col("item", "물질"), col("stage", "지금 단계"), col("since", "이 단계가 시작된 판정"), col("hours", "이어진 시간", "시간"),
            col("n_alert_starts", "기간 중 주의 이상 시작"), col("n_ai_starts", "기간 중 AI 사전 예측 시작"), col("changed", "마지막으로 바뀜"), col("changed_at", "바뀐 판정 시각"),
            col("changed_rule", "바뀐 판정의 이유(규칙)")]
    return ToolResult("decision_history", "ok", title, cols, out[:MAX_ROWS], {"n": len(out), "n_decisions": len(rows)}, meta,
                      notices=["판정은 30분마다라 '언제부터'는 판정 시각 단위입니다. 실제 측정값이 바뀐 때는 측정 조회로 보십시오."])


def decision_check(db: Db, scope: Scope, item: str | None, period: Period, obs_as_of: datetime | None) -> ToolResult:
    items = [item] if item in ITEMS else list(ITEMS)
    st = {s["stack_key"]: s for s in _stacks(db, scope)}
    title = f"{scope.label} AI 예측과 그 뒤 실측"
    meta = Meta(item="·".join(ITEM_LABEL[i] for i in items), period_label=period.label, start=period.start, end=period.end, as_of=obs_as_of, basis=_BASIS)
    rows = db.query("""SELECT d.measured_at, d.stack_key, d.item, d.stage, d.rule, d.ratio_pct, d.entry_prob_60m, d.pred_ratio_60m, o.max_ratio, o.max_at, o.n_ok, o.last_ratio
                       FROM ml.decision d LEFT JOIN LATERAL (
                           SELECT max(m.ratio_pct) AS max_ratio, (array_agg(m.measured_at ORDER BY m.ratio_pct DESC))[1] AS max_at, count(*) AS n_ok,
                                  (array_agg(m.ratio_pct ORDER BY m.measured_at DESC))[1] AS last_ratio
                           FROM obs.measurement_30m m WHERE m.stack_key = d.stack_key AND m.item = d.item AND m.status_code = 0 AND m.value IS NOT NULL
                             AND m.measured_at > d.measured_at AND m.measured_at <= d.measured_at + interval '60 minutes') o ON TRUE
                       WHERE d.stack_key = ANY(%s) AND d.item = ANY(%s) AND d.measured_at >= %s AND d.measured_at < %s
                       ORDER BY d.measured_at DESC""", [list(st), items, period.start, period.end])
    if not rows:
        return ToolResult("decision_check", "empty", title=title, meta=meta, notices=[f"{period.label}에 AI 판정 기록이 없습니다."])
    out, counts = [], {"맞춤": 0, "놓침": 0, "헛예측": 0, "맞음(진입 없음)": 0, "결과 대기": 0, "대상 아님": 0, "판단 불가": 0}
    for r in rows:
        if r["stage"] == "판단 보류" or r["ratio_pct"] is None:
            verdict = "판단 불가"
        elif float(r["ratio_pct"]) >= RISK:
            verdict = "대상 아님"  # 판정 때 이미 위험 이상
        elif obs_as_of is None or r["measured_at"] + WINDOW > obs_as_of:
            verdict = "결과 대기"
        elif not r["n_ok"]:
            verdict = "판단 불가"  # 그 뒤 60분 정상 값이 없다
        else:
            said, hit = r["rule"] in AI_WARN_RULES, float(r["max_ratio"]) >= RISK
            verdict = {(True, True): "맞춤", (False, True): "놓침", (True, False): "헛예측", (False, False): "맞음(진입 없음)"}[(said, hit)]
        counts[verdict] += 1
        s = st[r["stack_key"]]
        out.append({"subject": f"{s['display_name']} 굴뚝 {s['stack_code']}", "stack_key": r["stack_key"], "item": ITEM_LABEL[r["item"]], "at": r["measured_at"],
                    "said": "AI 사전 예측(진입 예상)" if r["rule"] in AI_WARN_RULES else "진입 예상 아님", "stage": r["stage"], "ratio_then": r["ratio_pct"],
                    "prob_pct": None if r["entry_prob_60m"] is None else round(r["entry_prob_60m"] * 100), "pred_pct": r["pred_ratio_60m"],
                    "max_after": None if r["max_ratio"] is None else round(float(r["max_ratio"]), 1), "max_at": r["max_at"],
                    "grade_after": grade_of(float(r["max_ratio"])) if r["max_ratio"] is not None else None, "verdict": verdict})
    order = {"놓침": 0, "헛예측": 1, "맞춤": 2, "맞음(진입 없음)": 3, "결과 대기": 4, "대상 아님": 5, "판단 불가": 6}
    out.sort(key=lambda x: (order[x["verdict"]], -x["at"].timestamp()))
    cols = [col("subject", "굴뚝"), col("item", "물질"), col("at", "판정 시각"), col("said", "그때 예측"), col("ratio_then", "판정 때 비율", "%"),
            col("prob_pct", "진입 점수(모델 참고)", "%"), col("pred_pct", "60분 뒤 예측 비율", "%"), col("max_after", "그 뒤 60분 실측 최고", "%"), col("max_at", "최고 시각"),
            col("grade_after", "그 뒤 단계"), col("verdict", "결과")]
    return ToolResult("decision_check", "ok", title, cols, out[:MAX_ROWS], {"n": len(out), **{f"n_{k}": v for k, v in counts.items()}}, meta,
                      notices=["맞춤·놓침은 판정 뒤 60분 안 실측 최고가 위험(90%) 이상이었는지로만 봅니다. 예측은 참고값이라 빗나갈 수 있고, 빗나간 원인은 이 자료로 알 수 없습니다."])
