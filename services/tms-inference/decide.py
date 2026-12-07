"""④ 판정 = 룰 엔진 (spec 019 FR-014~FR-020, research R11, data-model §3).

판정 대상 전체(데이터 부족·상태 이상 포함)에 대해 규칙 파일(rules.json)의 규칙을 위에서부터 보고
처음 맞는 규칙의 단계로 정한다. 모델 응답은 숫자(분류 확률·회귀 예측값)만 쓰고,
응답에 단계 같은 판정 칸이 있어도 쓰지 않는다(FR-018). 판정 결과는 결과 버킷 gold/decisions/(정본).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import common

RULES_PATH = Path(__file__).resolve().parent / "rules.json"
CONDITIONS = {"status_not_ok", "eligible", "has_model", "ratio_gte", "ratio_lt",
              "prob_gte", "prob_lt", "pred_gte", "pred_lt"}
BOOL_CONDITIONS = {"status_not_ok", "eligible", "has_model"}


def load_rules(path: Path | str = RULES_PATH) -> dict:
    """규칙 파일을 읽고 검사한다. 알 수 없는 조건·단계, 이름 중복, 마지막 '항상 맞음' 규칙 없음이면 실패(FR-019)."""
    rules = json.loads(Path(path).read_text(encoding="utf-8"))
    if not rules.get("version") or not isinstance(rules.get("rules"), list) or not rules["rules"]:
        raise ValueError("규칙 파일에 version과 rules가 있어야 한다")
    names = set()
    for r in rules["rules"]:
        name, when, stage = r.get("name"), r.get("when"), r.get("stage")
        if not name or name in names:
            raise ValueError(f"규칙 이름이 없거나 겹친다: {name!r}")
        names.add(name)
        if stage not in common.ALL_STAGES:
            raise ValueError(f"알 수 없는 단계: {name} → {stage!r}")
        if not isinstance(when, dict):
            raise ValueError(f"when은 객체여야 한다: {name}")
        unknown = sorted(set(when) - CONDITIONS)
        if unknown:
            raise ValueError(f"알 수 없는 조건 칸: {name} {unknown}")
        for k, v in when.items():
            if (k in BOOL_CONDITIONS) != isinstance(v, bool) or (k not in BOOL_CONDITIONS and not isinstance(v, (int, float))):
                raise ValueError(f"조건 값의 형이 맞지 않다: {name} {k}={v!r}")
    if rules["rules"][-1]["when"]:
        raise ValueError("마지막 규칙은 when이 비어 있어야 한다(어떤 행도 판정 없이 남지 않게)")
    for item, slot in (rules.get("primary_reg") or {}).items():
        if common.SLOTS.get(slot) != item or common.slot_kind(slot) != "reg":
            raise ValueError(f"primary_reg는 같은 물질의 회귀 슬롯이어야 한다: {item} → {slot!r}")
    return rules


def primary_reg_slots(rules: dict) -> dict[str, str]:
    """물질별 주 회귀 슬롯(판정 행 pred_ratio_60m에 쓰는 슬롯). 규칙 파일 primary_reg가 없으면 직접 회귀 {item}_reg.
    운영은 물질별 분류 1개 + 회귀 1개다. 직접·변화량 중 선정된 회귀를 설정으로 고른다(#106 E 리뷰, 2026-12-07)."""
    items = sorted(set(common.SLOTS.values()))
    return {it: (rules.get("primary_reg") or {}).get(it, f"{it}_reg") for it in items}


def _cmp(value, op: str, limit) -> bool:
    if value is None:  # 값이 없으면 비교 조건은 맞지 않는다
        return False
    return value >= limit if op == "gte" else value < limit


def matches(when: dict, row: dict) -> bool:
    for k, v in when.items():
        if k == "status_not_ok":
            ok = (row["status"] != "ok") == v
        elif k == "eligible":
            ok = bool(row["inference_eligible"]) == v
        elif k == "has_model":
            ok = (row["entry_prob_60m"] is not None or row["pred_ratio_60m"] is not None) == v
        else:
            field, op = k.rsplit("_", 1)
            value = {"ratio": row["ratio_pct"], "prob": row["entry_prob_60m"], "pred": row["pred_ratio_60m"]}[field]
            ok = _cmp(value, op, v)
        if not ok:
            return False
    return True


def judge(rules: dict, row: dict) -> tuple[str, str]:
    for r in rules["rules"]:
        if matches(r["when"], row):
            return r["stage"], r["name"]
    raise AssertionError("마지막 규칙이 항상 맞으므로 오지 않는다")


def model_values(predictions: dict[str, dict], primary_reg: dict[str, str] | None = None) -> dict[tuple, dict]:
    """슬롯별 응답 → {(stack_key, item, measured_at): {entry_prob_60m, pred_ratio_60m, model_ids}}.
    분류 슬롯은 확률만, 회귀 슬롯은 예측값만 쓴다. 그 밖의 칸(단계 등)은 보지 않는다."""
    primary_reg = primary_reg or {}
    out: dict[tuple, dict] = {}
    for slot, body in predictions.items():
        kind = common.slot_kind(slot)
        item = common.SLOTS[slot]
        field = "entry_prob_60m" if kind == "clf" else "pred_ratio_60m"
        # 판정 행에는 물질마다 값이 하나다: 분류는 {item}_clf, 회귀는 주 회귀 슬롯(primary_reg, 기본 직접 회귀 {item}_reg)만.
        # 다른 회귀 슬롯은 예측 기록(ml.prediction)과 채점에만 쓴다.
        primary = slot == (f"{item}_clf" if kind == "clf" else primary_reg.get(item, f"{item}_reg"))
        for p in body.get("predictions", []):
            key = (p["stack_key"], p["item"], p["measured_at"])
            v = out.setdefault(key, {"entry_prob_60m": None, "pred_ratio_60m": None, "model_ids": {}})
            if primary:
                v[field] = common.num(p.get(field))
            v["model_ids"][slot] = body.get("model_id")
    return out


def decide_rows(rules: dict, targets: list[dict], predictions: dict[str, dict]) -> list[dict]:
    values = model_values(predictions, primary_reg_slots(rules))
    out = []
    for t in targets:
        m = values.get((t["stack_key"], t["item"], t["measured_at"]), {})
        row = {
            **t,
            "entry_prob_60m": m.get("entry_prob_60m"),
            "pred_ratio_60m": m.get("pred_ratio_60m"),
        }
        stage, rule = judge(rules, row)
        out.append({
            "stack_key": t["stack_key"], "item": t["item"], "measured_at": t["measured_at"],
            "stage": stage, "rule": rule, "rules_version": rules["version"],
            "ratio_pct": t["ratio_pct"], "entry_prob_60m": row["entry_prob_60m"],
            "pred_ratio_60m": row["pred_ratio_60m"], "model_ids": m.get("model_ids", {}),
        })
    return out


def handler(event, context=None, s3=None, rules_path: Path | str = RULES_PATH):
    t0 = time.monotonic()
    if s3 is None:
        import boto3

        s3 = boto3.client("s3")
    rules = load_rules(rules_path)
    features = common.get_json(s3, *common.split_uri(event["features_uri"]))
    if features is None:
        raise RuntimeError(f"피처 파일이 없다: {event['features_uri']}")
    predictions = {}
    for slot, info in (event.get("slots") or {}).items():
        if info.get("status") == "ok" and info.get("uri"):  # 실패한 슬롯은 결과 없이 판정한다
            predictions[slot] = common.get_json(s3, *common.split_uri(info["uri"])) or {}
    rows = decide_rows(rules, features["rows"], predictions)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["stage"]] = counts.get(r["stage"], 0) + 1
    run_id = event["run_id"]
    uri = common.put_json(s3, common.RESULTS_BUCKET, common.gold_key("decisions", run_id), {
        "run_id": run_id, "as_of": features["as_of"], "rules_version": rules["version"],
        "slots": event.get("slots") or {}, "rows": rows,
    })
    common.log("decide", run_id=run_id, rules_version=rules["version"], n=len(rows), stage_counts=counts,
               slots=sorted(predictions), ms=round((time.monotonic() - t0) * 1000))
    return {"decisions_uri": uri, "rules_version": rules["version"], "stage_counts": counts}
