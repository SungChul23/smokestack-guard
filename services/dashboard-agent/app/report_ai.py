"""운영 요약 리포트 PDF의 'AI 요약' 상자(spec 322 AI 자리, 2026-12-04).

- 화면이 이미 받은 리포트 숫자를 보내면, 코드가 사실 목록(비율·차이·확률 %까지 미리 계산)을 만들고 모델은 요약 문장만 쓴다.
- 굴뚝별 예측(진입 확률·단계·예측 비율)은 모델이 아니라 AI 판정 표(ml.decision)에서 코드가 채운다(위험 등급도 화면 코드가 확률로 정함).
- 모델 응답은 10초 안에 와야 하고, 요약의 숫자가 사실 목록에 없으면 버린다(실패 → PDF는 한 줄 상자). 실측(12-04): 1.6~3.6초.
- 숫자·표·그래프는 항상 코드 값이다. AI 상자 안의 글만 모델이 쓴다(spec 322 FR-1 예외).
"""

from __future__ import annotations

import concurrent.futures
import json
import re
from datetime import datetime
from typing import Any

from app.tools.ml_labels import rule_ko

TIMEOUT_S = 10.0
MAX_STACKS = 40
ITEMS = {"nox": "NOx", "sox": "SOx"}
SYSTEM = """당신은 굴뚝 TMS 운영 리포트 PDF의 'AI 요약' 상자를 쓴다. 아래 [사실]만 근거로 쓴다.
- 출력은 JSON 한 개만: {"summary": "3문장 이내, 230자 이내, 합쇼체"}
- 숫자·이름·날짜는 [사실]에 적힌 그대로만 쓴다. 더하거나 빼거나 비율을 새로 계산하지 않는다.
- 용어: 허용기준(한계값 아님), 수신률(수신율 아님), 기준 대비 %, AI 판정 단계(정상·주의·경고·위험·초과), 60분 안 진입 확률.
- 첫 문장은 기간 전체(초과·수신률), 둘째 문장은 가장 주의할 굴뚝(AI 단계·진입 확률·초과가 큰 곳), 셋째 문장은 전날과의 차이.
- 법적 위반을 단정하지 않는다. 마크다운·목록 기호를 쓰지 않는다."""


def _n(v: Any) -> str | None:
    """사실 목록에 쓸 숫자 글자(소수 끝 0 정리). 없으면 None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f"{f:.1f}".rstrip("0").rstrip(".") if f != int(f) else str(int(f))


def latest_decisions(db: Any, keys: list[str]) -> dict[str, dict]:
    """굴뚝 키마다 가장 최근 판정(NOx 우선, 없으면 SOx). 표가 없거나 실패하면 빈 사전."""
    if not keys:
        return {}
    try:
        rows = db.query(
            """SELECT k.stack_key, d.item, d.stage, d.rule, d.ratio_pct, d.entry_prob_60m, d.pred_ratio_60m, d.measured_at
               FROM unnest(%s::text[]) AS k(stack_key) CROSS JOIN (VALUES ('nox'), ('sox')) AS it(item)
               JOIN LATERAL (SELECT * FROM ml.decision x WHERE x.stack_key = k.stack_key AND x.item = it.item
                             ORDER BY x.measured_at DESC LIMIT 1) d ON TRUE""",
            [keys[:MAX_STACKS]],
        )
    except Exception:  # noqa: BLE001 판정 표가 없거나 조회 실패: 예측 없이 요약만
        return {}
    out: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["item"] != "nox"):
        out.setdefault(r["stack_key"], r)
    return out


def forecasts(decisions: dict[str, dict]) -> dict[str, dict]:
    """PDF 굴뚝 행의 예측 한 줄(화면 normalizeAi 모양). 확률·예측 비율은 판정 표 그대로."""
    out = {}
    for key, d in decisions.items():
        out[key] = {"prob": d.get("entry_prob_60m"), "peak_pct": d.get("pred_ratio_60m") if d.get("pred_ratio_60m") is not None else d.get("ratio_pct"),
                    "window": "다음 60분", "reason": f"AI 판정 {d.get('stage')} — {rule_ko(d.get('rule'))}({ITEMS.get(d.get('item'), d.get('item'))})"}
    return out


def facts(payload: dict, decisions: dict[str, dict]) -> str:
    """모델에게 줄 사실 목록. 계산은 여기서 끝낸다(모델이 계산하지 않게)."""
    lines = [f"대상: {payload.get('target') or '-'} · 기간: {payload.get('period_label') or '-'} · 기준 시각: {payload.get('as_of') or '-'}"]
    rates = payload.get("reception") or {}
    for it, lab in ITEMS.items():
        if _n(rates.get(it)) is not None:
            lines.append(f"{lab} 수신률 {_n(rates.get(it))}%")
    for it, lab in ITEMS.items():
        c = (payload.get("change") or {}).get(it) or {}
        now, prev = c.get("exceed_now"), c.get("exceed_prev")
        if now is not None and prev is not None:
            diff = int(now) - int(prev)
            how = f"{abs(diff)}칸 많음" if diff > 0 else (f"{abs(diff)}칸 적음" if diff < 0 else "같음")
            lines.append(f"{lab} 초과 {int(now)}칸 (전날 {int(prev)}칸, 전날보다 {how})")
    for r in (payload.get("rows") or [])[:MAX_STACKS]:
        name = str(r.get("subject") or r.get("stack_key") or "")[:60]
        parts = []
        for it, lab in ITEMS.items():
            mx, lim = r.get(f"{it}_max"), r.get(f"{it}_limit")
            if mx is None:
                continue
            pct = f"(허용기준의 {_n(float(mx) / float(lim) * 100)}%)" if lim else ""
            parts.append(f"{lab} 최고 {_n(mx)} ppm{pct}, 초과 {int(r.get(f'{it}_exceed') or 0)}칸, 수신률 {_n(r.get(f'{it}_rate'))}%")
        d = decisions.get(str(r.get("stack_key")))
        if d:
            prob = d.get("entry_prob_60m")
            parts.append(f"AI 판정 {d.get('stage')}" + (f", 60분 안 진입 확률 {round(prob * 100)}%" if prob is not None else ""))
        lines.append(f"- {name}: " + " / ".join(parts))
    return "\n".join(lines)


_NUM = re.compile(r"\d+(?:\.\d+)?")


def unknown_numbers(text: str, source: str) -> list[str]:
    """요약에 있는데 사실 목록에 없는 숫자(굴뚝 번호·날짜 조각 포함해 그대로 비교)."""
    def norm(x: str) -> str:  # '03'·'3' 같게, '12.50'·'12.5' 같게
        return x.rstrip("0").rstrip(".") if "." in x else str(int(x))

    have = {norm(x) for x in _NUM.findall(source)}
    bad = []
    for x in _NUM.findall(text):
        if norm(x) not in have:
            bad.append(x)
    return bad


def summarize(payload: dict, db: Any, bedrock: Any, model_id: str, now: datetime) -> dict:
    """PDF의 summary.ai 한 덩어리. 실패해도 예측(판정 표)은 채운다."""
    keys = [str(r.get("stack_key")) for r in (payload.get("rows") or []) if r.get("stack_key")]
    dec = latest_decisions(db, keys)
    src = facts(payload, dec)
    basis = max((d["measured_at"] for d in dec.values() if d.get("measured_at")), default=None)
    base = {"forecasts": forecasts(dec), "model": model_id.split(".")[-1][:40] if model_id else "", "generated_at": now.isoformat(timespec="minutes"),
            "basis_at": basis.isoformat(timespec="minutes") if basis else None, "target": "다음 60분(AI 판정 기준)", "_facts_chars": len(src)}

    def call() -> dict:
        return bedrock.converse(modelId=model_id, system=[{"text": SYSTEM}], messages=[{"role": "user", "content": [{"text": "[사실]\n" + src}]}],
                                inferenceConfig={"maxTokens": 500, "temperature": 0})

    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(call)
    ex.shutdown(wait=False)  # 늦은 호출은 버린다(기다리지 않음)
    done, _ = concurrent.futures.wait([fut], timeout=TIMEOUT_S)
    if not done:  # 상한 초과(모델 쪽 TimeoutError와 구분한다: 3.11부터 같은 예외 이름)
        return {**base, "status": "failed", "summary": "", "error": f"{int(TIMEOUT_S)}초 안에 요약이 오지 않음"}
    if fut.exception() is not None:
        return {**base, "status": "failed", "summary": "", "error": f"모델 호출 실패({type(fut.exception()).__name__})"}
    resp = fut.result()
    text = "".join(p.get("text", "") for p in resp["output"]["message"]["content"])
    usage = resp.get("usage") or {}
    base["_tokens"] = {"in": int(usage.get("inputTokens", 0)), "out": int(usage.get("outputTokens", 0))}
    try:
        summary = str(json.loads(text[text.index("{"): text.rindex("}") + 1]).get("summary") or "").strip()
    except (ValueError, AttributeError):
        return {**base, "status": "failed", "summary": "", "error": "응답 형식 오류"}
    bad = unknown_numbers(summary, src)
    if not summary or bad:
        return {**base, "status": "failed", "summary": "", "error": "숫자 확인 실패" if bad else "빈 요약", "_bad": bad}
    return {**base, "status": "ok", "summary": summary, "error": ""}
