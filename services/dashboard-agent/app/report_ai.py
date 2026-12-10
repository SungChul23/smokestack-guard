"""운영 요약 리포트 PDF의 'AI 요약' 상자(spec 322 AI 자리, 2026-12-04, 12-07 보강).

- 화면이 이미 받은 리포트 숫자를 보내면, 코드가 사실 목록(비율·차이·확률 %까지 미리 계산)을 만들고 모델은 요약 문장만 쓴다.
- 12-07: 카드 숫자를 되읽기만 하던 문제 → 기간(period_start·period_end)이 오면 서버가 흐름(구간별 최고의 오름·내림),
  마지막 값, 근접 칸, 끊김(횟수·길이, 직전 기간과 비교), 직전 기간 최고를 계산해 넣고, 모델은 카드에 없는 점을 쓴다.
  기준 대비·수신률은 카드처럼 내림한다(68.9 → 68%, 89.58 → 89.5%).
- 굴뚝별 예측(진입 점수·단계·예측 비율)은 모델이 아니라 AI 판정 표(ml.decision)에서 코드가 채운다. 등급(높음·보통·낮음)은 붙이지 않고 수치만(12-09).
  판단 보류면 확률·예상 최고를 비운다. 판정 시각을 예측 대상 글에 적는다(리포트 기간과 다른 때일 수 있다).
- 모델 응답은 10초 안에 와야 하고, 요약의 숫자가 사실 목록에 없으면 버린다(실패 → PDF는 한 줄 상자). 실측(12-04): 1.6~3.6초.
- 숫자·표·그래프는 항상 코드 값이다. AI 상자 안의 글만 모델이 쓴다(spec 322 FR-1 예외).
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.tools.core import SLOT, is_exceed
from app.tools.ml_labels import rule_ko

TIMEOUT_S = 10.0
MAX_STACKS = 40
FLOW_STACKS = 5  # 흐름을 계산해 넣는 굴뚝 수(기준 대비 최고가 높은 순)
HOLD = "판단 보류"
RISK_PCT = 90.0  # 이미 이 이상이면 진입 예측 대상이 아니다
KST = timezone(timedelta(hours=9))
ITEMS = {"nox": "NOx", "sox": "SOx"}  # AI 판정(예측)이 있는 물질


def _shown(payload: dict) -> dict[str, tuple[str, str]]:
    """리포트 표에 넣은 물질 → (이름, 단위)(12-09: 7종 중 2종). 화면이 보내지 않으면(예전 화면) NOx·SOx·ppm."""
    its = payload.get("items") or [{"id": k, "label": v, "unit": "ppm"} for k, v in ITEMS.items()]
    return {str(x["id"]): (str(x.get("label") or x["id"]), str(x.get("unit") or "ppm")) for x in its if isinstance(x, dict) and x.get("id")}
SYSTEM = """당신은 굴뚝 TMS 운영 리포트 PDF의 'AI 요약' 상자를 쓴다. 아래 [사실]만 근거로 쓴다.
이 상자 둘레의 카드·표·그래프와 [기본 요약](코드가 쓴 줄)에 초과 시간, 최고값과 기준 대비 %, 수신률, 직전 기간 대비, 표에 넣지 않은 물질의 초과가 이미 숫자로 있다. 그것을 되풀이하지 않는다.
코드 규칙으로는 쓸 수 없는 것, 곧 여러 사실을 엮어 읽은 의견을 쓴다: 값이 어떤 모양으로 움직였는지, 여러 사실이 함께 가리키는 것, 무엇을 먼저 확인하면 좋을지와 그 까닭.
- 출력은 JSON 한 개만: {"summary": "3문장 이내, 260자 이내, 합쇼체"}
- 숫자·이름·시각은 [사실]에 적힌 그대로만 쓴다. 더하거나 빼거나 반올림하거나 비율을 새로 계산하지 않는다.
- 첫 문장(110자 안, 본문 상자에는 첫 문장만 보인다): 이 기간에서 가장 눈여겨볼 점에 대한 의견. 흐름·몰린 때·변화를 엮어서 쓴다.
- 둘째 문장: 첫 문장과 다른 볼 점(끊김·수신 변화, 직전 기간과의 차이, 표에 넣지 않은 물질). 표에 넣지 않은 물질에 초과·근접이 있으면 표의 물질과 함께 확인할 필요가 있는지 의견을 쓴다.
- 셋째 문장: [사실]에 AI 판정이 있을 때만. 판정 시각을 함께 쓰고, 판단 보류면 그 이유와 예측을 참고하기 어렵다는 것만 쓴다. AI 판정이 없으면 셋째 문장을 쓰지 않는다.
- 의견은 단정하지 않는다('…로 보입니다', '…부터 확인하는 것이 좋겠습니다'). 원인(가동·설비·기상)은 가능성으로도 지어내지 않는다. 법적 위반을 단정하지 않는다.
- 굴뚝이 여럿이면 [흐름]이 있는 굴뚝 가운데 가장 주의할 곳의 이름을 들어 쓴다.
- 용어: 허용기준(한계값 아님), 수신률(수신율 아님), 기준 대비 %, AI 판정 단계(정상·주의·경고·위험·초과), 60분 안 위험 진입 점수(모델 참고, 확률이 아니다. 높다·낮다로 등급을 매기지 않고 숫자 그대로 쓴다).
- 마크다운·목록 기호를 쓰지 않는다."""

PROMPT_VER = hashlib.sha256(SYSTEM.encode()).hexdigest()[:12]  # 지시문이 바뀌면 저장한 요약을 쓰지 않는다
CACHE_DAYS = 30


PAST_NOTE = "지난 기간 리포트라 AI 예측(다음 60분)은 넣지 않았습니다. 예측은 진행 중인 기간의 리포트에만 넣습니다."


def is_past(payload: dict) -> bool:
    """끝난 기간의 리포트인가(12-09 결정): AI 예측(다음 60분)은 최신 리포트에만 넣는다. 지난 자료를 보는 사람에게 최신 예측은 필요 없고,
    끝난 기간은 숫자가 바뀌지 않으니 요약을 한 번 만들어 저장해 다시 쓴다. 화면이 in_progress를 보내면 그 값, 없으면 기간 끝 ≤ 마지막 칸 시각('오늘 현재까지'는 기간 끝이 마지막 칸 다음이라 진행 중)."""
    if payload.get("in_progress") is not None:
        return not bool(payload["in_progress"])
    end, as_of = _dt(payload.get("period_end")), _dt(payload.get("as_of"))
    return bool(end and as_of and end <= as_of)


def cache_key(payload: dict, decisions: dict[str, dict], model_id: str) -> str:
    """같은 리포트인지: 화면이 보낸 숫자·기간 전부 + 굴뚝별 최신 판정(시각·단계·물질) + 모델 + 지시문 판."""
    sig = sorted((k, str(d.get("measured_at")), str(d.get("stage")), str(d.get("item"))) for k, d in decisions.items())
    raw = json.dumps({"p": payload, "d": sig, "m": model_id, "v": PROMPT_VER}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def cache_get(conn: Any, key: str) -> dict | None:
    """저장한 요약. 표가 없거나(마이그레이션 304 전) 실패하면 None(저장 없이 진행)."""
    if conn is None:
        return None
    from app.conversation_store import _commit, _rollback, _rows

    try:
        rows = _rows(conn, f"SELECT result FROM app.report_ai_cache WHERE cache_key = %s AND created_at > now() - interval '{CACHE_DAYS} days'", [key])
        _commit(conn)
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None
    return rows[0]["result"] if rows else None


def cache_put(conn: Any, key: str, result: dict) -> None:
    if conn is None:
        return
    from psycopg.types.json import Jsonb

    from app.conversation_store import _commit, _rollback, _rows

    try:
        _rows(conn, "INSERT INTO app.report_ai_cache (cache_key, result) VALUES (%s, %s) "
                    "ON CONFLICT (cache_key) DO UPDATE SET result = EXCLUDED.result, created_at = now()", [key, Jsonb(result)])
        _commit(conn)
    except Exception:  # noqa: BLE001 저장 실패는 답에 영향 없음
        _rollback(conn)


def _n(v: Any) -> str | None:
    """사실 목록에 쓸 숫자 글자(소수 끝 0 정리). 없으면 None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f"{f:.1f}".rstrip("0").rstrip(".") if f != int(f) else str(int(f))


def _pct(v: Any) -> str | None:
    """기준 대비 %: 카드처럼 정수로 내림(68.9 → 68)."""
    return None if v is None else str(math.floor(float(v)))


def _rate(v: Any) -> str | None:
    """수신률: 카드처럼 소수 한 자리로 내림(89.58 → 89.5)."""
    return None if v is None else _n(math.floor(float(v) * 10) / 10)


def _hm(t: datetime) -> str:
    return f"{t:%H:%M}"


def _md_hm(t: datetime) -> str:
    return f"{t:%m-%d %H:%M}"


def _dt(v: Any) -> datetime | None:
    """ISO 글자 → KST 시각(시간대 없음, obs와 같은 모양). 못 읽으면 None."""
    if not v:
        return None
    try:
        d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone(KST).replace(tzinfo=None) if d.tzinfo else d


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
    """PDF 굴뚝 행의 예측 한 줄(화면 normalizeAi 모양). 점수·예측 비율은 판정 표 그대로, 등급은 붙이지 않는다(12-09: 수치로만).
    - prob = 60분 안 위험(90%) 진입 점수(모델 참고, 실제 확률로 단정하지 않는다).
    - 판단 보류면 점수·예상 최고를 비운다(12-07: '판단 불가'와 '예상 최고 117%'가 함께 나와 오해를 샀다).
    - 판정 때 이미 90% 이상이면 진입 예측 대상이 아니라 점수를 비우고 그 실측을 근거에 적는다(화면 isAlreadyInRisk와 같다)."""
    out = {}
    for key, d in decisions.items():
        hold = d.get("stage") == HOLD
        ratio = d.get("ratio_pct")
        already = not hold and ratio is not None and float(ratio) >= RISK_PCT
        peak = None if hold or already else (d.get("pred_ratio_60m") if d.get("pred_ratio_60m") is not None else ratio)
        at = f" · {_md_hm(d['measured_at'])} 판정" if d.get("measured_at") else ""
        lab = ITEMS.get(d.get("item"), d.get("item"))
        reason = (f"판정 때 이미 기준의 {_pct(ratio)}%({lab}) — 위험 이상이라 진입 예측 대상이 아님{at}" if already
                  else f"AI 판정 {d.get('stage')} — {rule_ko(d.get('rule'))}({lab}){at}")
        out[key] = {"prob": None if hold or already else d.get("entry_prob_60m"), "peak_pct": peak, "window": "다음 60분", "reason": reason}
    return out


def _blocks(start: datetime, end: datetime) -> tuple[timedelta, str]:
    """흐름을 볼 구간 길이와 이름 모양: 하루 이하 4시간, 7일 이하 하루, 그 밖 7일."""
    span = end - start
    if span <= timedelta(days=1):
        return timedelta(hours=4), "hm"
    return (timedelta(days=1), "md") if span <= timedelta(days=7) else (timedelta(days=7), "md")


def _gaps(ok: set[datetime], start: datetime, cap: datetime) -> tuple[int, int, int]:
    """[start, cap)에서 정상 값이 없는 칸 수, 끊김 횟수, 가장 긴 끊김 칸 수."""
    empty = runs = longest = cur = 0
    t = start
    while t < cap:
        if t in ok:
            cur = 0
        else:
            empty += 1
            cur += 1
            runs += cur == 1
            longest = max(longest, cur)
        t += SLOT
    return empty, runs, longest


def flow(db: Any, keys: list[str], start: datetime, end: datetime, as_of: datetime | None, items: Any = ITEMS) -> dict[tuple[str, str], dict]:
    """굴뚝·물질별 흐름 사실(코드 계산). 기간 [start, end), 끝은 최신 칸 다음을 넘지 않는다. 직전 기간은 바로 앞의 같은 길이."""
    if not keys or end <= start:
        return {}
    cap = min(end, as_of + SLOT) if as_of else end
    pstart = start - (end - start)
    rows = db.query(
        """SELECT stack_key, item, measured_at, value, ratio_pct FROM obs.measurement_30m
           WHERE stack_key = ANY(%s) AND measured_at >= %s AND measured_at < %s AND status_code = 0 AND value IS NOT NULL
           ORDER BY stack_key, item, measured_at""",
        [keys, pstart, cap],
    )
    step, fmt = _blocks(start, end)
    out: dict[tuple[str, str], dict] = {}
    for key in keys:
        for it in items:
            cur = [r for r in rows if r["stack_key"] == key and r["item"] == it and r["measured_at"] >= start]
            prev = [r for r in rows if r["stack_key"] == key and r["item"] == it and r["measured_at"] < start]
            if not cur:
                continue
            blocks = []
            b = start
            while b < end:
                inb = [r for r in cur if b <= r["measured_at"] < b + step and r["ratio_pct"] is not None]
                if inb:
                    top = max(inb, key=lambda r: r["ratio_pct"])
                    name = f"{_hm(b)}~{_hm(b + step) if (b + step).time() != datetime.min.time() else '24:00'}" if fmt == "hm" else f"{b:%m-%d}"
                    blocks.append((name, math.floor(float(top["ratio_pct"]))))
                b += step
            raw = [float(r["ratio_pct"]) for r in cur if r["ratio_pct"] is not None]
            pcts = [math.floor(p) for p in raw]
            last = cur[-1]
            empty, runs, longest = _gaps({r["measured_at"] for r in cur}, start, cap)
            p_empty = _gaps({r["measured_at"] for r in prev}, pstart, start)[0]
            out[(key, it)] = {
                "blocks": blocks, "kind": _kind([p for _, p in blocks]),
                "lo": min(pcts) if pcts else None, "hi": max(pcts) if pcts else None,
                "last_at": last["measured_at"], "last_pct": None if last["ratio_pct"] is None else math.floor(float(last["ratio_pct"])),
                "near": sum(1 for p in raw if p >= 90 and not is_exceed(p)), "exceed": sum(1 for p in raw if is_exceed(p)),
                "exceed_at": [r["measured_at"] for r in cur if is_exceed(r["ratio_pct"])],
                "empty": empty, "runs": runs, "longest": longest, "prev_empty": p_empty if prev else None,
                "prev_hi": max((math.floor(float(r["ratio_pct"])) for r in prev if r["ratio_pct"] is not None), default=None),
            }
    return out


def _kind(seq: list[int]) -> str:
    """구간별 최고(기준 대비 %)의 모양. 3구간 미만은 말하지 않는다."""
    if len(seq) < 3:
        return ""
    if max(seq) - min(seq) <= 3:
        return "평탄"
    mid = sorted(seq)[len(seq) // 2]
    high = [i for i, p in enumerate(seq) if p - mid >= 10]
    if len(high) == 1 and all(abs(p - mid) <= 3 for i, p in enumerate(seq) if i != high[0]):
        return f"{high[0] + 1}번째 구간만 높음"
    up = all(b >= a for a, b in zip(seq, seq[1:], strict=False))
    down = all(b <= a for a, b in zip(seq, seq[1:], strict=False))
    if up and seq[-1] - seq[0] >= 3:
        return "조금씩 오름"
    if down and seq[0] - seq[-1] >= 3:
        return "조금씩 내림"
    return "오르내림"


def _flow_lines(lab: str, f: dict) -> list[str]:
    seq = " → ".join(f"{n} {p}%" for n, p in f["blocks"])
    lines = [f"  [흐름] {lab} 구간별 최고(기준 대비): {seq}" + (f" ({f['kind']})" if f["kind"] else "")]
    tail = " (기간 최고와 같음)" if f["last_pct"] is not None and f["last_pct"] == f["hi"] else ""
    rng = f"{f['lo']}~{f['hi']}%" if f["lo"] != f["hi"] else f"{f['hi']}%로 같음"
    lines.append(f"  [흐름] {lab} 기준 대비 범위 {rng}, 마지막 값 {_hm(f['last_at'])} {f['last_pct']}%{tail}")
    ex = f"(초과 시각 {_hm(f['exceed_at'][0])}~{_hm(f['exceed_at'][-1])})" if f["exceed_at"] else ""
    lines.append(f"  [흐름] {lab} 초과 {f['exceed']}칸{ex}, 근접(90~100%) {f['near']}칸")
    gap = f"  [끊김] {lab} 값 없는 칸 {f['empty']}칸({_n(f['empty'] * 0.5)}시간)"
    if f["empty"]:
        gap += f", 끊김 {f['runs']}번, 가장 긴 끊김 {_n(f['longest'] * 0.5)}시간"
    if f["prev_empty"] is not None:
        gap += f" · 직전 기간 값 없는 시간 {_n(f['prev_empty'] * 0.5)}시간"
    lines.append(gap)
    if f["prev_hi"] is not None:
        lines.append(f"  [비교] {lab} 직전 기간 최고(기준 대비) {f['prev_hi']}%, 이번 기간 {f['hi']}%")
    return lines


def facts(payload: dict, decisions: dict[str, dict], flows: dict[tuple[str, str], dict] | None = None, past: bool = False) -> str:
    """모델에게 줄 사실 목록. 계산은 여기서 끝낸다(모델이 계산하지 않게). 비율·수신률은 카드처럼 내림."""
    flows = flows or {}
    end = _dt(payload.get("period_end"))
    basis = "" if past else f" · 기준 시각: {payload.get('as_of') or '-'}"  # 끝난 기간은 기준 시각이 요약에 들어가지 않게(저장해 다시 쓴다)
    lines = [f"대상: {payload.get('target') or '-'} · 기간: {payload.get('period_label') or '-'}{basis}"]
    shown = {k: v[0] for k, v in _shown(payload).items()}
    unit = {k: v[1] for k, v in _shown(payload).items()}
    rates = payload.get("reception") or {}
    for it, lab in shown.items():
        if _rate(rates.get(it)) is not None:
            lines.append(f"{lab} 수신률 {_rate(rates.get(it))}%")
    for it, lab in shown.items():
        c = (payload.get("change") or {}).get(it) or {}
        now, prev = c.get("exceed_now"), c.get("exceed_prev")
        if now is not None and prev is not None:
            diff = int(now) - int(prev)
            how = f"{abs(diff)}칸 많음" if diff > 0 else (f"{abs(diff)}칸 적음" if diff < 0 else "같음")
            lines.append(f"{lab} 초과 {int(now)}칸 (직전 기간 {int(prev)}칸, 직전 기간보다 {how})")
    for r in (payload.get("rows") or [])[:MAX_STACKS]:
        key = str(r.get("stack_key"))
        name = str(r.get("subject") or r.get("stack_key") or "")[:60]
        parts = []
        for it, lab in shown.items():
            mx, lim = r.get(f"{it}_max"), r.get(f"{it}_limit")
            if mx is None:
                parts.append(f"{lab} 기간 안 정상 값 없음")
                continue
            pct = f"(허용기준의 {_pct(float(mx) / float(lim) * 100)}%)" if lim else ""
            parts.append(f"{lab} 최고 {_n(mx)} {unit[it]}{pct}, 초과 {int(r.get(f'{it}_exceed') or 0)}칸, 수신률 {_rate(r.get(f'{it}_rate'))}%")
        d = decisions.get(key)
        if d:
            at = d.get("measured_at")
            when = f"{_md_hm(at)} 판정" + (", 리포트 기간 뒤의 판정" if at and end and at >= end else "") if at else "판정 시각 모름"
            if d.get("stage") == HOLD:
                parts.append(f"AI 판정 {HOLD}({when}, 이유: {rule_ko(d.get('rule'))}, 예측값 없음)")
            else:
                prob, ratio = d.get("entry_prob_60m"), d.get("ratio_pct")
                if ratio is not None and float(ratio) >= RISK_PCT:  # 이미 위험 이상: 진입 점수는 쓰지 않는다
                    parts.append(f"AI 판정 {d.get('stage')}({when}, 판정 때 이미 기준의 {_pct(ratio)}%라 진입 예측 대상 아님)")
                else:
                    parts.append(f"AI 판정 {d.get('stage')}({when})" + (f", 60분 안 위험 진입 점수 {round(prob * 100)}%(모델 참고)" if prob is not None else ""))
        lines.append(f"- {name}: " + " / ".join(parts))
        for it, lab in shown.items():
            if (key, it) in flows:
                lines.extend(_flow_lines(lab, flows[(key, it)]))
    other = payload.get("other_items") or {}
    if other:  # 표에 넣지 않은 물질(12-09): 기본 요약 줄과 같은 사실 + 최고 기준 대비·수신률
        lines.append("[표에 넣지 않은 물질]")
        for o in other.values():
            top = f", 가장 많은 곳 {o['exceed_top'][0]['subject']} {o['exceed_top'][0]['slots']}칸" if o.get("exceed_top") else ""
            peak = f", 최고 기준 대비 {_pct(o['top_pct'])}%({o.get('top_subject')})" if o.get("top_pct") is not None else ""
            rate = f", 수신률 {_rate(o['rate'])}%" if _rate(o.get("rate")) is not None else ""
            lines.append(f"- {o['label']}: 잰 굴뚝 {o.get('n_stacks')}곳, 초과 {o.get('exceed_slots', 0)}칸(굴뚝 {o.get('exceed_stacks', 0)}곳{top}), 근접 {o.get('near_slots', 0)}칸{peak}{rate}")
    basic = basic_lines(payload)
    if basic:
        lines.append("[기본 요약] " + " ".join(basic))
    return "\n".join(lines)


def basic_lines(payload: dict) -> list[str]:
    """코드가 쓰는 기본 요약 줄(12-09 결정 가): AI가 없거나 실패해도 PDF에 늘 나간다. 지금은 표에 넣지 않은 물질 한 줄."""
    from app.tools.report import other_items_line

    line = other_items_line(payload.get("other_items") or {})
    return [line] if line else []


def _flow_keys(payload: dict) -> list[str]:
    """흐름을 계산할 굴뚝: 기준 대비 최고가 높은 순 FLOW_STACKS개."""
    def worst(r: dict) -> float:
        return max((float(r[f"{i}_max"]) / float(r[f"{i}_limit"]) for i in _shown(payload) if r.get(f"{i}_max") is not None and r.get(f"{i}_limit")), default=-1.0)

    rows = [r for r in (payload.get("rows") or [])[:MAX_STACKS] if r.get("stack_key")]
    return [str(r["stack_key"]) for r in sorted(rows, key=worst, reverse=True)[:FLOW_STACKS]]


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
    past = is_past(payload)
    dec = {} if past else latest_decisions(db, keys)  # 끝난 기간: 예측 칸은 비우고 판정을 읽지 않는다
    conn = getattr(db, "conn", None)
    key = cache_key({k: v for k, v in payload.items() if k not in ("as_of", "in_progress")} if past else payload, dec, model_id)  # 끝난 기간은 기준 시각이 바뀌어도 같은 요약
    hit = cache_get(conn, key)
    if hit and hit.get("status") == "ok":  # 같은 리포트를 다시 뽑음: 저장한 요약(모델 호출 없음, 12-07)
        return {**hit, "cached": True, "_facts_chars": 0}
    start, end = _dt(payload.get("period_start")), _dt(payload.get("period_end"))
    flows: dict = {}
    if start and end:
        try:
            flows = flow(db, _flow_keys(payload), start, end, _dt(payload.get("as_of")), list(_shown(payload)))
        except Exception:  # noqa: BLE001 흐름 계산 실패: 카드 숫자만으로 요약(지금까지와 같음)
            flows = {}
    src = facts(payload, dec, flows, past=past)
    basis = max((d["measured_at"] for d in dec.values() if d.get("measured_at")), default=None)
    target = "" if past else (f"다음 60분({_md_hm(basis)} AI 판정 기준)" if basis else "다음 60분(AI 판정 기준)")
    base = {"forecasts": forecasts(dec), "model": model_id.split(".")[-1][:40] if model_id else "", "generated_at": now.isoformat(timespec="minutes"),
            "basis_at": basis.isoformat(timespec="minutes") if basis else None, "target": target, "basic": basic_lines(payload), "_facts_chars": len(src), "_flows": len(flows)}
    if past:
        base["forecast_note"] = PAST_NOTE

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
    out = {**base, "status": "ok", "summary": summary, "error": ""}
    cache_put(conn, key, {k: v for k, v in out.items() if not k.startswith("_")})
    return out
