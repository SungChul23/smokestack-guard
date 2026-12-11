"""AI 판정 결과 조회(spec 324). 추론 흐름(spec 019)이 쓰는 ml.decision·ml.explanation·ml.run을 읽기만 한다.

- 최종 단계는 규칙 파일(rules.json)이 정하고, 모델은 진입 확률·예측 비율·설명만 낸다. 그래서 모델이 바뀌어도 이 조회는 그대로다.
- ml.prediction(모델 응답 원문)은 읽지 않는다: values 칸의 모양은 모델(E 코드)마다 다르다. 필요한 값은 ml.decision에 옮겨져 있다.
- 빈 칸(확률·예측·설명 없음)은 0으로 바꾸지 않는다. 사용자 말은 바인딩 인자로만 들어간다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import (
    GRADES,
    ITEM_LABEL,
    ITEMS,
    LAG_NOTICE_HOURS,
    Db,
    Meta,
    Scope,
    ToolResult,
    col,
    grade_of,
)
from app.tools.ml_labels import (
    AI_WARN_RULES,
    ALERT_STAGES,
    BASIS_NOTE,
    PROB_NOTE,
    STAGE_ORDER,
    feature_text,
    rule_ko,
    stage_label,
)

STALE = timedelta(minutes=60)  # 판정 기준 시각이 최신 측정보다 이보다 늦으면 알린다(예약 :20·:50, 적재 :15·:45 → 보통 0~30분)
PROB_THRESHOLD = 0.5  # '곧 넘을 곳'의 개수 집계 기준(목록은 순위로 보인다). E의 임계값이 정해지면 바꾼다
MAX_TOP = 30
_STAGE_SQL = "CASE d.stage " + " ".join(f"WHEN '{k}' THEN {v}" for k, v in STAGE_ORDER.items()) + " ELSE -1 END"
_BASIS = "AI 판정 결과(30분마다 규칙 파일이 단계를 정하고, 모델은 진입 확률만 냅니다)."
_STD = "단계는 팀 규칙(기준 대비 70·80·90·100%)이며 법적 위반 여부를 판정하지 않습니다."


SLOT = timedelta(minutes=30)
RECHECK_RATIO = 70  # 앞선 판정 뒤 최신 실측이 이 % 이상이면 그 판정이 틀릴 수 있다고 알린다(12-09 결정)
HORIZON = timedelta(minutes=60)  # 판정이 내다보는 끝(분류: 30·60분 뒤 90% 진입, 회귀: 60분 뒤 한 점)


def _latest_obs(db: Db, keys: list[tuple[str, str]], now: datetime | None) -> dict[tuple[str, str], dict]:
    """굴뚝·물질마다 최신 실측 한 칸과(상태가 정상이 아니면) 그 앞의 마지막 정상 칸(E 요청 01: 전체 최대 시각으로 가리지 않는다).
    obs.measurement_30m의 기본 키(stack_key, item, measured_at)로 찾는다."""
    if not keys:
        return {}
    at = "AND m.measured_at <= %s" if now else ""
    rows = db.query(
        f"""SELECT k.sk, k.it, o.measured_at, o.ratio_pct, o.status_code, c.display_ko, ok.measured_at AS ok_at, ok.ratio_pct AS ok_ratio
            FROM unnest(%s::text[], %s::text[]) AS k(sk, it)
            JOIN LATERAL (SELECT m.measured_at, m.ratio_pct, m.status_code FROM obs.measurement_30m m
                          WHERE m.stack_key = k.sk AND m.item = k.it {at} ORDER BY m.measured_at DESC LIMIT 1) o ON TRUE
            LEFT JOIN ref.status_code c ON c.code = o.status_code
            LEFT JOIN LATERAL (SELECT m.measured_at, m.ratio_pct FROM obs.measurement_30m m
                               WHERE m.stack_key = k.sk AND m.item = k.it AND m.status_code = 0 AND m.ratio_pct IS NOT NULL {at}
                               ORDER BY m.measured_at DESC LIMIT 1) ok ON o.status_code <> 0""",
        [[k for k, _ in keys], [i for _, i in keys], *([now, now] if now else [])],
    )
    return {(r["sk"], r["it"]): r for r in rows}


def score_text(stage: str | None, p: float | None) -> str:
    """진입 점수 글(E 요청 06): 0보다 크고 1% 미만은 '1% 미만', 값 없음은 0이 아니라 '예측 없음'(이유와 함께). 모델 점수이며 확률로 단정하지 않는다."""
    if p is None:
        return "예측 없음(판단 보류: 측정 상태 이상)" if stage == "판단 보류" else "예측 없음(이 판정에 모델 점수 없음)"
    if 0 < p < 0.01:
        return "1% 미만"
    return f"{round(p * 100)}%"


def ai_facts(r: dict, obs: dict | None, now: datetime | None) -> dict:
    """판정 한 줄 + 그 굴뚝·물질의 최신 실측 → 사실 칸(E 요청 01·03·06). 문장이 아니라 코드가 정한 값·표시."""
    at = r["measured_at"]
    out: dict = {"decided_at": at, "target_at": at + HORIZON, "score": score_text(r.get("stage"), r.get("entry_prob_60m"))}
    if not obs:
        out.update(obs_state="실측 없음", freshness="판정만 있음(이 굴뚝·물질의 실측 칸 없음)")
        return out
    ok = obs["status_code"] == 0 and obs["ratio_pct"] is not None
    out.update(obs_at=obs["measured_at"], obs_state="정상 측정" if ok else (obs["display_ko"] or f"상태 {obs['status_code']}"),
               obs_ratio_pct=obs["ratio_pct"] if ok else None, obs_grade=grade_of(obs["ratio_pct"]) if ok else None)
    if not ok and obs.get("ok_at"):  # 최신 칸이 점검·미수신이면 직전 정상값을 '지금'으로 쓰지 않는다(지난 값으로만)
        out.update(last_ok_at=obs["ok_at"], last_ok_ratio_pct=obs["ok_ratio"])
    newer = int((obs["measured_at"] - at) / SLOT) if obs["measured_at"] > at else 0
    out["freshness"] = f"이전 예측(판정 뒤 실측 {newer}칸이 더 있음)" if newer else "최신 판정(판정 시각 = 최신 실측)"
    if newer and ok and obs["ratio_pct"] >= RECHECK_RATIO:  # 12-09: 앞선 판정 뒤 실측이 높아졌다. 평가가 바뀔 수 있다는 사실만 알린다
        out["recheck"] = f"이 예측은 최신 실측({obs['measured_at']:%H:%M}) 전에 한 것이라, 지금 실측이 기준의 {RECHECK_RATIO}% 이상인 상황에서는 평가가 틀릴 수 있습니다."
    out["entry_target"] = ("해당 없음(지금 실측이 이미 위험 이상, 위험이 이어질지는 단정하지 않음)" if out.get("obs_grade") in ("위험", "초과")
                           else "60분 안 위험(90%) 진입 예측 대상")
    if now and now - obs["measured_at"] > timedelta(hours=LAG_NOTICE_HOURS):
        out["lag"] = f"실측이 {int((now - obs['measured_at']).total_seconds() // 3600)}시간 늦음"
    return out


AI_COLS = [col("decided_at", "판정 시각"), col("freshness", "판정 시점"), col("obs_at", "최신 실측 시각"), col("obs_state", "최신 실측 상태"),
           col("obs_ratio_pct", "최신 실측 기준 대비", "%"), col("obs_grade", "최신 실측 단계"), col("last_ok_at", "마지막 정상 측정 시각(지난 값)"),
           col("last_ok_ratio_pct", "마지막 정상 기준 대비(지난 값)", "%"), col("score", "60분 안 위험 진입 점수(모델 참고, 확률로 단정 못 함)"),
           col("entry_target", "진입 예측 대상"), col("target_at", "예측이 내다본 끝 시각"), col("recheck", "알림")]


def _items(item: str | None) -> list[str]:
    return [item] if item in ITEMS else list(ITEMS)


def _last_run(db: Db) -> str:
    rows = db.query("SELECT as_of, result FROM ml.run ORDER BY started_at DESC LIMIT 1")
    if not rows:
        return "AI 판정 결과가 아직 없습니다(추론 실행 기록 없음)."
    r = rows[0]
    why = {"skipped_no_model": "모델이 연결되지 않아 판정을 건너뜀", "partial": "일부만 판정함", "ok": "정상"}.get(r["result"], r["result"])
    return f"이 대상의 AI 판정 결과가 없습니다. 마지막 추론 실행: {r['as_of']:%Y-%m-%d %H:%M} 기준 · {why}." if r["as_of"] else "이 대상의 AI 판정 결과가 없습니다."


def _stale_notice(at: datetime | None, obs_as_of: datetime | None) -> list[str]:
    if at is None or obs_as_of is None or obs_as_of - at <= STALE:
        return []
    mins = int((obs_as_of - at).total_seconds() // 60)
    return [f"판정이 최신 측정({obs_as_of:%m-%d %H:%M})보다 {mins}분 늦습니다. 추론 실행이 멈췄을 수 있습니다."]


# 범위의 굴뚝 목록을 먼저 한 번만 계산해 고정한다(2026-12-04 운영: 사업장 범위의 '곧 넘을 곳'이 116초).
# ref.v_stack은 이름 이력으로 계산하는 뷰라, 사업장·지역 조건(s.site_id·si.region_*)이 걸리면 DB가 판정 행마다 뷰를 다시 계산하는
# 계획을 골랐다. MATERIALIZED로 한 번만 계산하고, 판정 표는 굴뚝마다 인덱스(decision_stack: stack_key, item, measured_at)로 찾는다.
_SCOPE_STACKS = """st AS MATERIALIZED (
    SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido
    FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id
    WHERE {where})"""


def _latest_rows(db: Db, scope: Scope, items: list[str], now: datetime | None = None) -> list[dict]:
    """범위의 굴뚝마다·물질마다 가장 최근 판정 한 줄(now가 있으면 그 시각까지)."""
    where, sp = scope.sql()
    at = "AND d.measured_at <= %s" if now else ""
    return db.query(
        f"""
        WITH {_SCOPE_STACKS.format(where=where)}
        SELECT d.stack_key, d.item, d.measured_at, d.stage, d.rule, d.rules_version, d.ratio_pct,
               d.entry_prob_60m, d.pred_ratio_60m, d.model_ids, st.stack_code, st.site_id, st.display_name,
               {_STAGE_SQL} AS stage_rank
        FROM st CROSS JOIN unnest(%s::text[]) AS it(item)
        JOIN LATERAL (
            SELECT * FROM ml.decision x
            WHERE x.stack_key = st.stack_key AND x.item = it.item {at.replace("d.", "x.")}
            ORDER BY x.measured_at DESC LIMIT 1
        ) d ON TRUE
        ORDER BY d.stack_key, d.item
        """,
        [*sp, items, *([now] if now else [])],
    )


def decision_status(db: Db, scope: Scope, item: str | None, view: str, obs_as_of: datetime | None, now: datetime | None = None) -> ToolResult:
    """굴뚝·사업장의 물질별 최신 판정. view=status(판정 상태) | cause(모델이 본 근거 후보 상위 3개)."""
    tool = "decision_status"
    rows = _latest_rows(db, scope, _items(item), now)
    title = f"{scope.label} AI 판정" + (" 근거" if view == "cause" else "")
    if not rows:
        return ToolResult(tool, "empty", title=title, notices=[_last_run(db)], meta=Meta(item=ITEM_LABEL.get(item or "", None), basis=_BASIS, standard_note=_STD))
    rows.sort(key=lambda r: (-r["stage_rank"], r["display_name"], r["stack_code"], r["item"]))
    at = max(r["measured_at"] for r in rows)
    versions = sorted({r["rules_version"] for r in rows})
    models = sorted({str(m) for r in rows for m in (r["model_ids"] or {}).values() if m})
    notices = _stale_notice(at, obs_as_of)
    meta = Meta(item=ITEM_LABEL.get(item or "", None), as_of=at, basis=_BASIS, standard_note=_STD)
    summary = {"view": view, "rules_version": ", ".join(versions), "model_ids": models, "stale": bool(notices), "n": len(rows),
               "stages": {r["item"] + ":" + r["stack_key"]: r["stage"] for r in rows}}
    if view == "cause":
        out = []
        alert = [r for r in rows if r["stage"] in ALERT_STAGES]  # '왜 경고야': 주의 이상인 물질만(없으면 모두). 12-04 점검에서 정상 물질 근거까지 나옴
        for r in alert or rows:
            # 12-08 E 요청 05: 진입 점수 근거는 분류 슬롯에서만(모자라면 있는 만큼, 회귀 설명을 끼워 넣지 않는다).
            # 60분 뒤 예측 비율의 근거(회귀 슬롯)는 따로, 기여를 %p로
            ex = db.query(
                """SELECT slot, rank, feature, contribution, value FROM ml.explanation
                   WHERE measured_at = %s AND stack_key = %s AND item = %s AND slot = ANY(%s)
                   ORDER BY slot, rank""",
                [r["measured_at"], r["stack_key"], r["item"], [f"{r['item']}_clf", f"{r['item']}_reg"]],
            )
            clf = [e for e in ex if e["slot"].endswith("_clf")][:3]
            reg = [e for e in ex if e["slot"].endswith("_reg")][:3]
            base = {"stack_key": r["stack_key"], "stack": f"{r['display_name']} 굴뚝 {r['stack_code']}", "item": ITEM_LABEL[r["item"]], "stage": r["stage"],
                    "stage_label": stage_label(r["stage"], r["rule"]), "rule_id": r["rule"], "rule": rule_ko(r["rule"])}
            if not clf:
                out.append({**base, "kind": "진입 점수 근거", "n": None, "basis": "모델 설명 없음"})
            for e in clf:
                out.append({**base, "kind": "진입 점수 근거", "n": e["rank"], "basis": feature_text(e["feature"], e["value"], e["contribution"])})
            for e in reg:
                out.append({**base, "kind": "60분 뒤 예측 비율 근거", "n": e["rank"], "basis": feature_text(e["feature"], e["value"], e["contribution"], kind="reg")})
        summary["has_explanation"] = any(x["n"] is not None for x in out)
        cols = [col("stack", "굴뚝"), col("item", "물질"), col("stage_label", "단계"), col("rule", "판정 이유(규칙)"), col("kind", "근거 종류"), col("n", "순위"), col("basis", "모델이 본 근거 후보")]
        return ToolResult(tool, "ok", title=title, columns=cols, rows=out, summary=summary, meta=meta, notices=[BASIS_NOTE, *notices])
    has_pred = any(r["pred_ratio_60m"] is not None for r in rows)
    obs = _latest_obs(db, [(r["stack_key"], r["item"]) for r in rows], now)
    out = [{**ai_facts(r, obs.get((r["stack_key"], r["item"])), now),
        "stack_key": r["stack_key"], "stack": f"{r['display_name']} 굴뚝 {r['stack_code']}", "item": ITEM_LABEL[r["item"]], "stage": r["stage"], "rule": rule_ko(r["rule"]),
        "stage_label": stage_label(r["stage"], r["rule"]), "rule_id": r["rule"], "ratio_pct": r["ratio_pct"], "prob_pct": None if r["entry_prob_60m"] is None else round(r["entry_prob_60m"] * 100),
        **({"pred_pct": r["pred_ratio_60m"]} if has_pred else {}), "at": r["measured_at"],
    } for r in rows]
    cols = [col("stack", "굴뚝"), col("item", "물질"), col("stage_label", "단계"), col("rule", "판정 이유(규칙)"), col("ratio_pct", "판정 때 비율(실측)", "%"),
            *([col("pred_pct", "60분 뒤 예측 비율(모델)", "%")] if has_pred else []), *AI_COLS]
    summary["n_previous"] = sum(1 for x in out if str(x.get("freshness", "")).startswith("이전 예측"))
    return ToolResult(tool, "ok", title=title, columns=cols, rows=out, summary=summary, meta=meta, notices=[*notices, PROB_NOTE])


def entry_list(db: Db, scope: Scope, items: list[str], top_n: int | None, obs_as_of: datetime | None, now: datetime | None = None) -> ToolResult:
    """60분 안 위험 진입을 예측한 굴뚝만(AI 사전 예측), 진입 점수가 높은 순. 굴뚝마다 한 줄.
    forecast는 단계가 높은 순이라 이미 초과한 굴뚝이 목록을 채웠다(12-10 팀 시험: '곧 위험해질 곳 5곳'에 초과한 곳)."""
    label = "·".join(ITEM_LABEL[i] for i in items)
    title = f"{scope.label} AI 사전 예측({label}, 60분 안 위험 진입)"
    meta = Meta(item=label, basis=_BASIS, standard_note=_STD)
    where, sp = scope.sql()
    got: list[dict] = []
    times: dict[str, datetime] = {}
    n = n_hold = 0
    for it in items:
        t = db.query(f"SELECT max(measured_at) AS t FROM ml.decision WHERE item = %s{' AND measured_at <= %s' if now else ''}", [it, *([now] if now else [])])[0]["t"]
        if t is None:
            continue
        times[it] = t
        rows = db.query(
            f"""WITH {_SCOPE_STACKS.format(where=where)}
                SELECT d.stack_key, d.item, d.measured_at, st.stack_code, st.display_name, st.region_sido, d.stage, d.rule, d.ratio_pct, d.entry_prob_60m
                FROM st JOIN ml.decision d ON d.measured_at = %s AND d.stack_key = st.stack_key AND d.item = %s""", [*sp, t, it])
        n += len(rows)
        n_hold += sum(r["stage"] == "판단 보류" for r in rows)
        got += [r for r in rows if r["rule"] in AI_WARN_RULES]
    if not times:
        return ToolResult("forecast", "empty", title=title, notices=[_last_run(db)], meta=meta)
    meta.as_of = max(times.values())
    got.sort(key=lambda r: (-(r["entry_prob_60m"] if r["entry_prob_60m"] is not None else -1), -(r["ratio_pct"] or 0), r["stack_key"], r["item"]))
    obs = _latest_obs(db, [(r["stack_key"], r["item"]) for r in got], now)
    out: dict[str, dict] = {}
    passed: list[str] = []  # 판정 뒤에 들어온 실측이 이미 위험 이상: '곧'이 아니다
    for r in got:
        name, facts = f"{r['display_name']} 굴뚝 {r['stack_code']}", ai_facts(r, obs.get((r["stack_key"], r["item"])), now)
        if facts.get("obs_grade") in ("위험", "초과"):
            passed.append(f"{name} {ITEM_LABEL[r['item']]} {facts['obs_ratio_pct']:.1f}%")
        elif r["stack_key"] in out:
            out[r["stack_key"]]["also"] = ITEM_LABEL[r["item"]]
        else:
            out[r["stack_key"]] = {**facts, "rank": len(out) + 1, "stack_key": r["stack_key"], "subject": name, "stack": name, "region": r["region_sido"], "item": ITEM_LABEL[r["item"]],
                                   "stage": r["stage"], "stage_label": stage_label(r["stage"], r["rule"]), "rule": rule_ko(r["rule"]), "rule_id": r["rule"], "ratio_pct": r["ratio_pct"],
                                   "prob_pct": None if r["entry_prob_60m"] is None else round(r["entry_prob_60m"] * 100)}
    rows_out = list(out.values())[: max(1, min(int(top_n or MAX_TOP), MAX_TOP))]
    summary = {"entry": True, "n": n, "n_hold": n_hold, "n_ai_warn": len(out), "n_passed": len(passed), "n_rows_total": len(out)}
    notices = _stale_notice(min(times.values()), obs_as_of)
    if n_hold:
        notices.append(f"판정 {n}건 중 {n_hold}건은 판단 보류(점검·가동중지·미수신 등)라 예측하지 않았습니다.")
    if passed:
        notices.append(f"예측한 뒤 실측이 이미 위험 이상이 되어 목록에서 뺀 곳: {', '.join(passed[:5])}{f' 외 {len(passed) - 5}건' if len(passed) > 5 else ''}.")
    if not out:
        head = f"{meta.as_of:%Y-%m-%d %H:%M} 기준 {scope.label}" + ("에는 AI 판정 결과가 없습니다." if not n else "에서 60분 안 위험 진입을 예측한 굴뚝이 없습니다.")
        return ToolResult("forecast", "empty", title=title, summary=summary, meta=meta, notices=[head, *notices])
    cols = [col("rank", "순위"), col("stack", "굴뚝"), col("region", "지역"), col("item", "물질"), col("ratio_pct", "판정 때 비율(실측)", "%"), *AI_COLS]
    if any("also" in x for x in rows_out):
        cols.append(col("also", "함께 예측된 물질"))
    return ToolResult("forecast", "ok", title=title, columns=cols, rows=rows_out, summary=summary, meta=meta, notices=[*notices, PROB_NOTE])


def forecast(db: Db, scope: Scope, item: str, top_n: int, obs_as_of: datetime | None, threshold: float = PROB_THRESHOLD, now: datetime | None = None) -> ToolResult:
    """최신 기준 시각에서 단계 높은 순 → 진입 확률 높은 순 상위 N곳(판단 보류·정상이면서 확률 없는 곳은 뺀다)."""
    tool = "forecast"
    item = item if item in ITEMS else "nox"
    top_n = max(1, min(int(top_n or 10), MAX_TOP))
    title = f"{scope.label} 곧 넘을 곳({ITEM_LABEL[item]}, AI 판정)"
    meta = Meta(item=ITEM_LABEL[item], basis=_BASIS, standard_note=_STD)
    t = (db.query("SELECT max(measured_at) AS t FROM ml.decision WHERE item = %s AND measured_at <= %s", [item, now]) if now
         else db.query("SELECT max(measured_at) AS t FROM ml.decision WHERE item = %s", [item]))[0]["t"]  # OR 조건은 인덱스를 못 쓴다
    if t is None:
        return ToolResult(tool, "empty", title=title, notices=[_last_run(db)], meta=meta)
    meta.as_of = t
    where, sp = scope.sql()
    base = """FROM st JOIN ml.decision d ON d.measured_at = %s AND d.stack_key = st.stack_key AND d.item = %s"""
    # 주의 이상은 실측만(12-07 결정 가): 모델이 올린 판정(model_entry)은 stage가 '경고'여도 지금 실측 비율의 등급(주의 70 이상)으로 센다.
    # AI 사전 예측은 n_ai_warn으로 따로 센다
    cnt = db.query(
        f"""WITH {_SCOPE_STACKS.format(where=where)}
            SELECT count(*) AS n,
                   count(*) FILTER (WHERE (d.rule <> ALL(%s) AND d.stage = ANY(%s)) OR (d.rule = ANY(%s) AND d.ratio_pct >= %s)) AS n_alert,
                   count(*) FILTER (WHERE d.entry_prob_60m >= %s) AS n_prob,
                   count(*) FILTER (WHERE d.stage = '판단 보류') AS n_hold,
                   count(*) FILTER (WHERE d.rule = ANY(%s)) AS n_ai_warn {base}""",
        [*sp, sorted(AI_WARN_RULES), list(ALERT_STAGES), sorted(AI_WARN_RULES), dict(GRADES)["주의"], threshold, sorted(AI_WARN_RULES), t, item],
    )[0]
    rows = db.query(
        f"""WITH {_SCOPE_STACKS.format(where=where)}
            SELECT d.stack_key, st.stack_code, st.display_name, st.region_sido, d.stage, d.rule, d.ratio_pct, d.entry_prob_60m, {_STAGE_SQL} AS stage_rank
            {base} WHERE d.stage <> '판단 보류' AND (d.stage <> '정상' OR d.entry_prob_60m IS NOT NULL)
            ORDER BY stage_rank DESC, d.entry_prob_60m DESC NULLS LAST, d.ratio_pct DESC NULLS LAST, d.stack_key
            LIMIT %s""",
        [*sp, t, item, top_n],
    )
    summary = {"n": cnt["n"], "n_alert": cnt["n_alert"], "n_prob": cnt["n_prob"], "n_ai_warn": cnt["n_ai_warn"], "threshold_pct": round(threshold * 100), "top_n": top_n}
    notices = [*_stale_notice(t, obs_as_of), PROB_NOTE]
    if not rows:  # 비었다고 안전하다는 뜻은 아니다: 판정이 없거나 판단 보류(측정 상태 이상)뿐이면 그렇게 말한다(12-07 감중: 가동중지 굴뚝에 '없습니다')
        at = f"{t:%Y-%m-%d %H:%M} 기준 {scope.label}"
        if not cnt["n"]:
            head = f"{at}에는 AI 판정 결과가 없습니다."
        elif cnt["n_hold"] == cnt["n"]:
            head = f"{at}의 판정 {cnt['n']}건이 모두 판단 보류입니다(측정 상태 이상: 점검·가동중지·미수신 등이라 예측하지 않음)."
        else:
            hold = f" 판단 보류 {cnt['n_hold']}건(측정 상태 이상)은 예측하지 않았습니다." if cnt["n_hold"] else ""
            head = f"{at}에 주의 이상이거나 진입 확률이 있는 굴뚝이 없습니다.{hold}"
        return ToolResult(tool, "empty", title=title, summary={**summary, "n_hold": cnt["n_hold"]}, meta=meta, notices=[head, *notices])
    obs = _latest_obs(db, [(r["stack_key"], item) for r in rows], now)
    out = [{**ai_facts({**r, "measured_at": t}, obs.get((r["stack_key"], item)), now), "rank": i, "stack_key": r["stack_key"], "subject": f"{r['display_name']} 굴뚝 {r['stack_code']}", "stack": f"{r['display_name']} 굴뚝 {r['stack_code']}", "region": r["region_sido"], "stage": r["stage"],
            "prob_pct": None if r["entry_prob_60m"] is None else round(r["entry_prob_60m"] * 100), "ratio_pct": r["ratio_pct"], "rule": rule_ko(r["rule"]),
            "stage_label": stage_label(r["stage"], r["rule"]), "rule_id": r["rule"]}
           for i, r in enumerate(rows, start=1)]
    cols = [col("rank", "순위"), col("stack", "굴뚝"), col("region", "지역"), col("stage_label", "단계"), col("ratio_pct", "판정 때 비율(실측)", "%"),
            col("rule", "판정 이유(규칙)"), *AI_COLS]
    summary["n_already_risk"] = sum(1 for x in out if str(x.get("entry_target", "")).startswith("해당 없음"))  # 현재 위험(실측)과 진입 예상을 나눠 센다(E 04)
    return ToolResult(tool, "ok", title=title, columns=cols, rows=out, summary=summary, meta=meta, notices=notices)
