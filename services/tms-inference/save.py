"""⑤ 저장 (spec 019 FR-021·FR-022·FR-025, data-model §4). VPC 안, RDS IAM 인증(tms_inference).

판정 파일(정본, gold/decisions/)을 화면용 복사본 ml.*에 옮긴다. 판정은 여기서 하지 않는다(④ decide).
- ml.run: 실행마다 1행
- ml.decision: (기준 시각, 굴뚝, 항목)마다 1행, 다시 실행하면 덮어씀
- ml.prediction·ml.explanation: 모델 응답(슬롯별, gold/predictions/)과 설명(SHAP). 모델이 붙은 뒤에만 채워짐
- ml.alert_sent: 단계가 오른 굴뚝·항목을 (굴뚝, 항목, 기준 시각)마다 한 번만 → 알림 대상(changed)
한 번의 문장으로 넣는다(jsonb_to_recordset). 같은 실행을 다시 넣어도 결과는 같다.
상태 머신이 RDS 존재·상태를 먼저 확인하고 db_host를 넣어 부른다(012와 같음).
"""
from __future__ import annotations

import json
import os
import time

import common

DB_USER = os.environ.get("DB_USER", "tms_inference")
CODE_URI = os.environ.get("CODE_URI", "")

RUN_SQL = """
INSERT INTO ml.run (run_id, as_of, source_changed_at, started_at, finished_at, n_targets, n_eligible,
                    stage_counts, slots, code_uri, rules_version, result, decisions_uri)
VALUES (:run_id, CAST(:as_of AS timestamp), CAST(:source_changed_at AS timestamptz), CAST(:started_at AS timestamptz),
        now(), :n_targets, :n_eligible, CAST(:stage_counts AS jsonb), CAST(:slots AS jsonb), :code_uri,
        :rules_version, :result, :decisions_uri)
ON CONFLICT (run_id) DO UPDATE SET
  finished_at = now(), n_targets = EXCLUDED.n_targets, n_eligible = EXCLUDED.n_eligible,
  stage_counts = EXCLUDED.stage_counts, slots = EXCLUDED.slots, code_uri = EXCLUDED.code_uri,
  rules_version = EXCLUDED.rules_version, result = EXCLUDED.result, decisions_uri = EXCLUDED.decisions_uri
"""

DECISION_SQL = """
INSERT INTO ml.decision (measured_at, stack_key, item, stage, rule, rules_version, ratio_pct,
                         entry_prob_60m, pred_ratio_60m, model_ids, run_id, written_at)
SELECT r.measured_at, r.stack_key, r.item, r.stage, r.rule, r.rules_version, r.ratio_pct,
       r.entry_prob_60m, r.pred_ratio_60m, COALESCE(r.model_ids, '{}'::jsonb), :run_id, now()
FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
  measured_at timestamp, stack_key text, item text, stage text, rule text, rules_version text,
  ratio_pct double precision, entry_prob_60m double precision, pred_ratio_60m double precision, model_ids jsonb)
ON CONFLICT (measured_at, stack_key, item) DO UPDATE SET
  stage = EXCLUDED.stage, rule = EXCLUDED.rule, rules_version = EXCLUDED.rules_version,
  ratio_pct = EXCLUDED.ratio_pct, entry_prob_60m = EXCLUDED.entry_prob_60m,
  pred_ratio_60m = EXCLUDED.pred_ratio_60m, model_ids = EXCLUDED.model_ids,
  run_id = EXCLUDED.run_id, written_at = EXCLUDED.written_at
"""


# 단계 상승 판정과 알림 중복 방지 (FR-023·FR-024, data-model §5).
# 이번 기준 시각의 판정을, 같은 굴뚝·항목의 "직전 판단 보류가 아닌 판정"과 비교한다.
# 판단 보류는 비교하지 않는다(보류 → 위험처럼 데이터가 돌아온 뒤 오른 경우는 보류 전 판정과 비교).
# 직전 판정이 없으면(처음 본 굴뚝) 알리지 않는다. ml.alert_sent에 새로 들어간 행만 돌려준다.
ALERT_SQL = """
WITH cur AS (
  SELECT stack_key, item, measured_at, stage, rule, ratio_pct
  FROM ml.decision
  WHERE measured_at = CAST(:as_of AS timestamp) AND stage <> '판단 보류'
), prev AS (
  -- 굴뚝·항목마다 인덱스 decision_stack(stack_key, item, measured_at)를 거꾸로 따라가 한 행만 읽는다.
  -- (12-09 전: 과거 판정 전체를 읽어 정렬하는 DISTINCT ON이라 표가 커질수록 느려짐, 회당 약 3.8초·임시 파일 66MB)
  SELECT cur.stack_key, cur.item, p.stage
  FROM cur
  CROSS JOIN LATERAL (
    SELECT d.stage FROM ml.decision d
    WHERE d.stack_key = cur.stack_key AND d.item = cur.item
      AND d.measured_at < cur.measured_at AND d.stage <> '판단 보류'
    ORDER BY d.measured_at DESC
    LIMIT 1
  ) p
), up AS (
  SELECT cur.*, prev.stage AS prev_stage
  FROM cur JOIN prev ON prev.stack_key = cur.stack_key AND prev.item = cur.item
  WHERE array_position(ARRAY['정상','주의','경고','위험','초과']::text[], cur.stage)
      > array_position(ARRAY['정상','주의','경고','위험','초과']::text[], prev.stage)
)
INSERT INTO ml.alert_sent (stack_key, item, measured_at, prev_stage, stage, rule, run_id, sent_at)
SELECT stack_key, item, measured_at, prev_stage, stage, rule, :run_id, now() FROM up
ON CONFLICT (stack_key, item, measured_at) DO NOTHING
RETURNING stack_key, item, prev_stage, stage, rule
"""

MAX_LISTED = 50  # 메일·상태 머신 페이로드(256KB)를 넘지 않게 목록은 앞 50개만, 수는 전부


def alert_message(as_of: str, run_id: str, changed: list[dict], total: int, ratios: dict) -> str:
    """사람이 읽는 알림 본문. 높은 단계부터."""
    order = {s: i for i, s in enumerate(common.STAGES)}
    lines = [f"기준 시각 {as_of.replace('T', ' ')[:16]} 판정에서 단계가 오른 굴뚝·항목 {total}개 (실행 {run_id})", ""]
    for c in sorted(changed, key=lambda c: (-order[c["stage"]], c["stack_key"], c["item"])):
        ratio = ratios.get((c["stack_key"], c["item"]))
        now = f", 현재 {ratio:.1f}%" if ratio is not None else ""
        lines.append(f"[{c['stage']}] {c['stack_key']} {c['item'].upper()}: {c['prev_stage']} → {c['stage']} ({c['rule']}{now})")
    if total > len(changed):
        lines.append(f"… 외 {total - len(changed)}개는 ml.alert_sent에서 확인")
    return "\n".join(lines)


PREDICTION_SQL = """
INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, "values", written_at,
                           history_cohort, shap_status, contribution_unit, base_value, raw_margin)
SELECT r.measured_at, r.stack_key, r.item, r.slot, :run_id, r.model_id, COALESCE(r."values", '{}'::jsonb), now(),
       r.history_cohort, r.shap_status, r.contribution_unit, r.base_value, r.raw_margin
FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
  measured_at timestamp, stack_key text, item text, slot text, model_id text, "values" jsonb,
  history_cohort text, shap_status text, contribution_unit text, base_value double precision, raw_margin double precision)
ON CONFLICT (measured_at, stack_key, item, slot) DO UPDATE SET
  run_id = EXCLUDED.run_id, model_id = EXCLUDED.model_id, "values" = EXCLUDED."values", written_at = EXCLUDED.written_at,
  history_cohort = EXCLUDED.history_cohort, shap_status = EXCLUDED.shap_status,
  contribution_unit = EXCLUDED.contribution_unit, base_value = EXCLUDED.base_value, raw_margin = EXCLUDED.raw_margin
"""

# 다시 실행하면 설명 순위 수가 달라질 수 있어 그 칸·슬롯의 설명을 지우고 새로 넣는다
EXPLANATION_DELETE_SQL = "DELETE FROM ml.explanation WHERE measured_at = CAST(:as_of AS timestamp) AND slot = :slot"
EXPLANATION_SQL = """
INSERT INTO ml.explanation (measured_at, stack_key, item, slot, rank, feature, contribution, value, value_unit)
SELECT r.measured_at, r.stack_key, r.item, r.slot, r.rank, r.feature, r.contribution, r.value, r.value_unit
FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
  measured_at timestamp, stack_key text, item text, slot text, rank smallint, feature text,
  contribution double precision, value double precision, value_unit text)
"""

KEY_FIELDS = ("stack_key", "item", "measured_at")
# 키·설명·키 변환 칸 밖의 응답 칸은 values(jsonb)에 그대로 (확률·예측값·entry_pred_60m·threshold 등)
NOT_VALUES = {*KEY_FIELDS, "as_of", "model_id", "shap", "explanation", "history_cohort"}


def prediction_rows(predictions: dict[str, dict]) -> tuple[list[dict], dict[str, list[dict]]]:
    """슬롯별 응답(E #100 형식) → (ml.prediction 행, {slot: ml.explanation 행}).
    설명은 shap.top3(순위 1..3)를 쓴다. 예전 모양 explanation 목록도 받는다."""
    preds, expl = [], {}
    for slot, body in sorted(predictions.items()):
        rows = expl.setdefault(slot, [])
        for p in body.get("predictions", []):
            key = {k: p[k] for k in KEY_FIELDS}
            shap = p.get("shap") if isinstance(p.get("shap"), dict) else {}
            preds.append({**key, "slot": slot, "model_id": p.get("model_id") or body.get("model_id"),
                          "values": {k: v for k, v in p.items() if k not in NOT_VALUES},
                          "history_cohort": p.get("history_cohort"), "shap_status": shap.get("status"),
                          "contribution_unit": shap.get("contribution_unit"),
                          "base_value": common.num(shap.get("base_value")), "raw_margin": common.num(shap.get("raw_margin"))})
            top = shap.get("top3") if shap else p.get("explanation")
            for rank, e in enumerate(top or [], start=1):
                rows.append({**key, "slot": slot, "rank": rank, "feature": str(e.get("feature")),
                             "contribution": common.num(e.get("contribution")), "value": common.num(e.get("value")),
                             "value_unit": e.get("value_unit")})
    return preds, expl


def run_result(invoke: dict) -> str:
    """ml.run.result: 슬롯이 없으면 skipped_no_model, 하나라도 실패면 partial (행이 없어 건너뛴 슬롯은 실패가 아님)."""
    if invoke.get("result") == "skipped_no_model":
        return "skipped_no_model"
    statuses = [s.get("status") for s in (invoke.get("slots") or {}).values()]
    return "partial" if any(st not in ("ok", "skipped") for st in statuses) else "ok"


def write(conn, event: dict, decisions: dict, predictions: dict[str, dict] | None = None) -> dict:
    """ml.run → ml.decision → ml.prediction·explanation → 단계 상승, 한 트랜잭션."""
    rows = decisions["rows"]
    invoke = event.get("invoke") or {}
    conn.run("BEGIN")
    try:
        conn.run(
            RUN_SQL,
            run_id=event["run_id"],
            as_of=decisions["as_of"],
            source_changed_at=event.get("source_changed_at"),
            started_at=event["started_at"],
            n_targets=len(rows),
            n_eligible=int((event.get("features") or {}).get("n_eligible", 0)),
            stage_counts=json.dumps((event.get("decide") or {}).get("stage_counts", {}), ensure_ascii=False),
            slots=json.dumps(invoke.get("slots") or {}, ensure_ascii=False),
            code_uri=CODE_URI or None,
            rules_version=decisions["rules_version"],
            result=run_result(invoke),
            decisions_uri=event["decisions_uri"],
        )
        changed = []
        if rows:
            conn.run(DECISION_SQL, run_id=event["run_id"], rows=json.dumps(rows, ensure_ascii=False))
            preds, expl = prediction_rows(predictions or {})
            if preds:
                conn.run(PREDICTION_SQL, run_id=event["run_id"], rows=json.dumps(preds, ensure_ascii=False))
            for slot, erows in expl.items():
                conn.run(EXPLANATION_DELETE_SQL, as_of=decisions["as_of"], slot=slot)
                if erows:
                    conn.run(EXPLANATION_SQL, rows=json.dumps(erows, ensure_ascii=False))
            got = conn.run(ALERT_SQL, as_of=decisions["as_of"], run_id=event["run_id"]) or []
            changed = [dict(zip(("stack_key", "item", "prev_stage", "stage", "rule"), r)) for r in got]
        conn.run("COMMIT")
    except Exception:
        conn.run("ROLLBACK")
        raise
    out = {"saved": len(rows), "n_predictions": len(prediction_rows(predictions or {})[0]),
           "n_changed": len(changed), "changed": changed[:MAX_LISTED]}
    if changed:
        ratios = {(r["stack_key"], r["item"]): r["ratio_pct"] for r in rows}
        out["message"] = alert_message(decisions["as_of"], event["run_id"], changed[:MAX_LISTED], len(changed), ratios)
    return out


def handler(event, context=None, s3=None, conn=None):
    t0 = time.monotonic()
    if s3 is None:
        import boto3

        s3 = boto3.client("s3")
    decisions = common.get_json(s3, *common.split_uri(event["decisions_uri"]))
    if decisions is None:
        raise RuntimeError(f"판정 파일이 없다: {event['decisions_uri']}")
    predictions = {}
    for slot, info in ((event.get("invoke") or {}).get("slots") or {}).items():
        if uri := common.prediction_uri(slot, info):  # 판정(④)과 같은 규칙: SOx 부분 이력 성공분도 저장
            predictions[slot] = common.get_json(s3, *common.split_uri(uri)) or {}
    own = conn is None
    if own:
        import db

        conn = db.connect(event["db_host"], int(event.get("db_port", 5432)), DB_USER)
    try:
        out = write(conn, event, decisions, predictions)
    finally:
        if own:
            conn.close()
    common.log("save", run_id=event["run_id"], saved=out["saved"], n_predictions=out["n_predictions"], n_changed=out["n_changed"],  # "changed"는 수집기 로그가 참·거짓으로 써서 OpenSearch 칸 형이 충돌
               ms=round((time.monotonic() - t0) * 1000))
    return out
