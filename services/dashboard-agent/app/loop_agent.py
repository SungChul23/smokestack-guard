"""반복형 에이전트(12-09): 모델이 도구를 부르고, 결과를 보고, 더 부르거나 답을 쓴다.

모델이 보는 것은 SYSTEM과 도구 정의(app/loop_tools.py)가 전부다. 길이는 tests/test_loop_agent.py가 묶는다.
틀린 답은 여기 문장을 늘려 고치지 않는다. 도구 이름·칸·돌려주는 결과를 고친다.
조회는 기존 함수(chat._run_tool)를 그대로 쓴다. 답의 숫자는 도구 결과와 값으로 대조하고(unsupported), 어긋나면 이유를 주고 한 번 다시 쓰게 한 뒤, 그래도 어긋나면 코드 문장으로 답한다.
빠진 요소가 있으면 폼·후보로 묻고, 같이 물은 나머지는 먼저 답한다. 채운 뒤에는 처음 질문으로 이어 돈다(filled, app/form_chain.py).
첫 호출은 도구를 꼭 고르게 한다(toolChoice any, 12-10): 조회하지 않고 답하거나 되묻던 것을 막는다. 조회가 필요 없는 말은 no_lookup으로 한 번에 끝낸다.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from itertools import pairwise
from typing import Any

from app.loop_tools import ASKED, BadCall, covers, inner_calls, tool_specs

MAX_TURNS = 4  # 모델 호출
MAX_TOOLS = 8  # 도구 실행
SHOW_ROWS = 40  # 화면 표와 모델이 보는 행 수(같게 둔다)
HISTORY = 30  # 모델에게 넘기는 직전 대화 턴(최대)
HISTORY_STEP = 20  # 30턴을 넘으면 앞을 20턴씩 한꺼번에 뺀다: 앞부분이 그대로라 연속 질문이 캐시를 읽는다
ANSWER_TOKENS = 1500  # 답 글 상한. 넘어서 끊기면 짧게 다시 쓰게 하고, 또 끊기면 온전한 줄까지만 보낸다
WRITE_GRACE_S = 10  # 시간 상한을 넘겼어도 조회한 것이 있으면 이 안에서는 답 쓰기를 한 번 부른다(화면은 60초까지 기다린다)
BODY_MAX = 24000  # 결과 한 건을 넘기는 글자 상한. 넘으면 글자가 아니라 행을 줄인다

SYSTEM = (
    "너는 굴뚝 자동측정(TMS) 운영 도우미다. 도구 결과에 있는 사실로만 한국어로 짧게 답한다. "
    "먼저 도구를 고른다. 장소·물질·기간을 말하지 않았으면 되묻지 말고 비워서 부른다(장소를 비우면 전국). "
    "결과를 보고 모자라면 도구를 더 부르고, 충분하면 답한다. 도구가 칸이 틀렸다고 하면 이유대로 고쳐 다시 부른다. "
    "답은 물은 것부터 말하고 물질, 단위, 측정 시각을 함께 적는다. 개수는 counts를 쓰고, 결과에 없는 숫자는 계산하거나 짐작하지 않는다. "
    "핵심 값만 **굵게** 쓰고, 여럿이면 '-' 목록 한 단계로 쓴다. 표·제목(#)·가로줄은 쓰지 않는다(표는 화면이 보여 준다). "
    "값이 없거나 허용기준이 없는 곳을 정상이라고 하지 않는다. 초과는 측정 사실이며 법적 위반이라고 단정하지 않는다. "
    "'지금'은 가장 최근에 들어온 측정 칸이다(공개 자료는 보통 70분쯤 늦다). "
    "배출량(유량 자료 없음), 여러 굴뚝 합계, 영상은 볼 수 없다."
)

# 결과와 함께 모델에게 주는 배경 사실(결과 종류마다 한 줄). 답 글이 아니라 결과를 읽는 법이다
_MEASURE = ("기준 대비 %는 그 굴뚝의 허용기준에 댄 값이다(굴뚝마다 기준이 다르다). 단계: 70% 이상 주의, 80% 이상 경고, 90% 이상 위험, 100% 이상 초과. "
            "정상이 아닌 상태의 칸은 판정에서 뺀다. 값이 없는 칸은 0이 아니라 없음이다. 측정값(ppm, mg/Sm³)은 농도이며 배출량이 아니다.")
_AI = ("AI 예측은 NOx·SOx만, 판정 시각부터 60분 안에 기준의 90%(위험)에 들어설지만 본다. 주의·경고에 들어설지는 예측하지 않는다. 경고가 아니라 참고이며, 단계는 실측 규칙이 정한다.")
BACKGROUND = {**dict.fromkeys(("now_status", "data", "surge", "period_report", "events", "missing", "stages"), _MEASURE),
              **dict.fromkeys(("decision_status", "decision_history", "decision_check", "forecast"), _AI), "needs_check": f"{_MEASURE} {_AI}",
              "explain": "말뜻만 적은 글이다. 벌금·처분·의무도 물었으면 doc_search_law로 이어서 찾는다.",
              "search_law": "'확인되지 않는다'는 찾은 문서에 근거가 없었다는 뜻이다. '아니다'·'없다'로 바꾸지 않는다. 찾은 근거에 없는 조문이나 금액은 말하지 않는다. 벌금·과태료·부과금은 서로 다르니 근거의 이름으로 말한다. 구간별 값은 빼지 않고 모두 적는다."}


# 결과 첫 줄: 무엇을 본 결과인지. 예측하지 않는 것을 '없다'로 읽지 않게(12-10)
LEAD = {"forecast": "예측한 것: 60분 안에 기준의 90%(위험)에 들어설지. 주의·경고에 들어설지는 예측하지 않으므로 그런 곳이 있는지 없는지 알 수 없다. '판정 때 비율'은 실측이다.\n"}
LEAD["decision_status"] = LEAD["forecast"]


# 폼·후보로 묻는 부분의 도구 결과(모델이 보는 글). 이 부분은 화면이 묻는다
ASKING = "이 부분은 대상이 정해지지 않아 화면이 사용자에게 묻고 있다. 이 부분은 답하거나 되묻지 않는다. 함께 물은 나머지만 답한다."


# 답만 쓰는 호출(도구 없음): 조회가 끝났거나 시간이 모자랄 때
WRITE_NOW = "조회는 끝났다. 위 결과로 처음 질문의 답을 짧게 쓴다. 여러 곳이면 앞 5곳과 전체 개수를 쓴다. 물은 것 중 결과에 없는 것은 아직 보지 않았다고 적고 이어서 물어 달라고 한다. 한도·도구·검사 이야기는 하지 않는다."
TOO_MANY = "이 부분은 이번에 조회하지 않았다. 조회한 것으로 답하고, 아직 보지 않은 것이 무엇인지 적어 이어서 물어 달라고 한다. 한도나 도구 이야기는 하지 않는다."


RESERVED = "아직 조회하지 않은 다른 것이 남아 이 부분은 이번에 조회하지 않았다. 남은 것을 먼저 조회한다."


def _asks_target(x: dict[str, Any]) -> bool:
    """어느 곳인지 몰라 물어야 한다는 신호. 글이 아니라 폼으로 묻는다(inner_calls)."""
    return x["name"] == "no_lookup" and (x.get("input") or {}).get("reason") == "need_target"


def enabled() -> bool:
    return os.environ.get("AGENT_LOOP", "0") == "1"


_NUM = re.compile(r"\d+(?:[.,:\-]\d+)*")
_LIST_NO = re.compile(r"^[\s>*\-#]*\d{1,2}[.)](?=\s)", re.M)  # 줄 앞의 목록 번호('6. ')는 값이 아니다


def _parts(tok: str) -> set[float]:
    return {float(x) for x in re.split(r"[.:\-]", tok.replace(",", "")) if x}


def _date_like(tok: str) -> bool:
    """날짜·시각 모양(11-05, 11:30, 11.05): 조각이 모두 두 자리 이하이거나 연도."""
    ps = re.split(r"[.:\-]", tok)
    return len(ps) > 1 and all(len(x) <= 2 or (i == 0 and len(x) == 4) for i, x in enumerate(ps)) and ("." not in tok or len(ps) == 2 and int(ps[0]) <= 12 and len(ps[1]) == 2)


def _rounded(tok: str, vals: set[float]) -> bool:
    """결과의 값을 반올림해 쓴 숫자인가(239.31 → 239.3, 1438.8 → 1,439). 정수로 줄이는 것은 100 이상만, 단계가 바뀌는 반올림(99.96 → 100.0)은 안 된다."""
    from app.tools.core import grade_of

    try:
        x = float(tok)
    except ValueError:
        return False
    d = len(tok.split(".")[1]) if "." in tok else 0
    return (d > 0 or x >= 100) and any(v != int(v) and abs(v - x) <= 0.5 * 10 ** -d + 1e-9 and grade_of(v) == grade_of(x) for v in vals)


def unsupported(answer: str, facts: str) -> list[str]:
    """답에 있는데 도구 결과에 없는 숫자. 값으로 비교한다(120 = 120.0). 날짜·시각(11.05, 11:30)은 조각마다 결과에 있으면 된다."""
    vals: set[float] = set()
    for t in _NUM.findall(facts):
        c = t.replace(",", "")
        vals |= _parts(c)
        try:
            vals.add(round(float(c), 2))
        except ValueError:
            pass
    bad = []
    for t in _NUM.findall(_LIST_NO.sub("", answer)):
        c = t.replace(",", "")
        try:
            if round(float(c), 2) in vals:
                continue
        except ValueError:
            pass
        if not _rounded(c, vals) and (not _date_like(c) or not _parts(c) <= vals):
            bad.append(t)
    return bad


def labeled_rows(d: dict[str, Any], n: int = SHOW_ROWS) -> list[dict[str, Any]]:
    """행을 화면 표의 열 이름(단위 포함)으로. 표에 없는 칸(숨은 id 등)은 뺀다.
    날것의 키(value·ratio_pct)는 뜻이 도구마다 달라(1시간 평균 옆의 '그 안 최대 %') 모델이 다른 값과 짝지었다(12-09 실측)."""
    cols = d.get("columns") or []
    rows = (d.get("rows") or [])[:n]
    if not cols:
        return rows
    name = {c["key"]: c["label"] + (f"({c['unit']})" if c.get("unit") else "") for c in cols}
    return [{name[k]: v for k, v in r.items() if k in name} for r in rows]


def _names(xs: list[str], n: int = 15, unit: str = "곳") -> str:
    xs = list(dict.fromkeys(xs))
    return ", ".join(xs[:n]) + (f" 외 {len(xs) - n}{unit}" if len(xs) > n else "")


def _spans(rows: list[dict[str, Any]]) -> list[str]:
    """시간 흐름에서 초과가 든 칸이 이어진 구간. 사이에 초과 없는 칸이나 값 없는 칸이 있으면 끊는다(12-10: 중간에 내려온 밤을 '계속 초과'라고 했다)."""
    ts = [datetime.fromisoformat(str(r["g0"])) for r in rows]
    step = min((b - a for a, b in pairwise(ts) if b > a), default=None)
    out: list[list[datetime]] = []
    for i, r in enumerate(rows):
        if not r.get("n_over"):
            continue
        if out and rows[i - 1].get("n_over") and ts[i] - ts[i - 1] == step:
            out[-1][1] = ts[i]
        else:
            out.append([ts[i], ts[i]])
    f = "%m-%d %H시"
    return [f"{a:{f}}" + (f"–{b:{f}}" if b > a else "") for a, b in out]


def _exceeded(d: dict[str, Any], listed: bool) -> list[str]:
    """초과가 든 줄(12-10: 현재 CO 126.3%를 빼고, 평균 64.2%만 보고 '정상'이라고 했다). listed: 초과 굴뚝 이름은 이미 적었다."""
    rows, meta = d.get("rows") or [], d.get("meta") or {}
    if d.get("tool") == "now_status" and not listed:
        return [f"지금 기준을 넘은 것: {_names(hit, 5, '건')}"] if (hit := [f"{r['subject']} {r['item']} {r['ratio_pct']}%" for r in rows if r.get("grade") == "초과"]) else []
    if d.get("tool") == "data" and (d.get("summary") or {}).get("by") == ["time"] and (spans := _spans([r for r in rows if r.get("g0")])):
        return [f"{meta.get('item') or ''} 초과가 든 구간은 {_names(spans, 12, '구간')}뿐이다. 구간과 구간 사이에는 초과가 없거나 값이 없으니 이어서 말하지 않는다. 가장 높던 칸 {max(r['top'] for r in rows if r.get('top') is not None)}%"]
    if d.get("tool") == "data" and any(r.get("top_grade") for r in rows):
        hit = [" ".join(str(r[k]) for k in ("g0", "g1", "g2") if r.get(k)) + f" 최고 {r['top']}%({r['n_over']}칸)" for r in rows if r.get("top_grade") == "초과"]
        lead = "평균과 별개로 " if (d.get("summary") or {}).get("agg") == "mean" else ""
        return [f"{lead}{meta.get('item') or ''} 기준을 넘은 칸이 있다: {_names(hit, 5, '건')}"] if hit else []
    return []


def must_say(d: dict[str, Any]) -> list[str]:
    """답에서 빠지면 사실이 달라지는 것을 표에서 뽑아 따로 적는다(12-10 Haiku 27문항: 값 없는 굴뚝을 빼고 '나머지는 정상', 초과 목록에 초과하지 않은 굴뚝)."""
    s, rows, out = d.get("summary") or {}, d.get("rows") or [], []
    c = s.get("stage_counts") or {}
    if c.get("값 없음") or c.get("일부 확인 불가"):
        out.append("정상이라고 할 수 없는 굴뚝: " + ", ".join(f"{k} {c[k]}곳" for k in ("값 없음", "일부 확인 불가") if c.get(k)))
    if d.get("tool") == "now_status" and c:
        for g in ("초과", "위험", "경고", "주의"):  # 굴뚝마다 가장 높은 단계 하나(행은 비율이 높은 순서)
            seen: dict[str, str] = {}
            for r in rows:
                seen.setdefault(r["subject"], r["grade"])
            if hit := [k for k, v in seen.items() if v == g]:
                out.append(f"{g} 굴뚝 {len(hit)}곳: {_names(hit)}")
    out += _exceeded(d, bool(c))
    n_all, n_seen = int(s.get("n_hit_stacks") or 0), len({r.get("stack_key") for r in rows})
    if s.get("condition") and n_all > n_seen > 0:
        out.append(f"조건({s['condition']})에 맞는 굴뚝은 모두 {n_all}곳이고 이 결과는 그중 {n_seen}곳이다")
    if s.get("higher"):
        out.append(f"이 목록에는 더 높은 단계({', '.join(f'{k} {n}곳' for k, n in s['higher'].items())})가 없다. 가장 높은 곳이나 초과한 곳을 물었으면 stage를 비우거나 초과로 다시 조회한다")
    if d.get("tool") == "decision_status" and (none := [f"{r.get('stack') or ''} {r.get('item') or ''}".strip() for r in rows if str(r.get("score") or "").startswith("예측 없음") and r.get("pred_pct") is None]):
        out.append(f"AI 예측이 없는 것: {_names(none, 8, '건')}. 예측이 없다고 말하고, 유지된다거나 괜찮을 것이라고 하지 않는다")
    sec = s.get("sections") or {}
    if d.get("tool") == "period_report" and not (sec.get("overview") or {}).get("single"):
        n = int((sec.get("overview") or {}).get("n_exceed_stacks") or 0)
        hit = [r["subject"] for r in rows if any(r.get(f"{i['id']}_exceed") for i in s.get("items") or [])]  # 행에는 7종이 다 있다: 개수와 같은 표시 물질만
        out.append(f"이 기간에 한 번이라도 표의 물질로 기준을 넘은 굴뚝 {n}곳(지금 넘고 있다는 뜻이 아니다)" + (f": {_names(hit)}. 이 밖의 굴뚝은 최고값이 높아도 넘지 않았다" if n and n == len(hit) else ""))
    if d.get("tool") == "search_law":
        out += [f"문서에서 확인하지 못한 것: {x.strip()}" for x in re.split(r"(?<=다\.)\s", str(s.get("text") or "").split("\n근거:")[0]) if "확인되지 않" in x]
    return out


def _for_model(res: Any, text: str, must: list[str] | None = None) -> str:
    d = res.to_dict()
    rows, total = labeled_rows(d), int((d.get("summary") or {}).get("n_rows_total") or len(d.get("rows") or []))
    body = {"status": d["status"], "background": BACKGROUND.get(d.get("tool") or ""), "answer": LEAD.get(d.get("tool") or "", "") + text, "rows": rows, "n_rows": total}
    meta = d.get("meta") or {}
    body.update({k: meta[v] for k, v in (("item", "item"), ("period", "period_label")) if meta.get(v)})  # 무엇을 어느 기간으로 본 결과인지
    sm = d.get("summary") or {}
    if counts := {k: sm[v] for k, v in (("조건에 맞는 굴뚝 수", "n_hit_stacks"), ("조건에 맞는 사업장 수", "n_hit_sites"), ("조회한 굴뚝 수", "n_stacks"), ("사업장 수", "n_sites"),
                                                  ("단계별 굴뚝 수(전체)", "stage_counts"), ("60분 안 위험 진입을 예측한 곳", "n_ai_warn"), ("전체 결측률(%)", "missing_rate")) if sm.get(v) is not None}:
        body["counts"] = counts
    if sm.get("condition"):
        body["condition"] = f"{sm['condition']}인 것만 본 결과"
    if must := (must_say(d) if must is None else must):
        body["답에 꼭 넣을 것"] = must
    if notes := [str(n) for n in d.get("notices") or [] if str(n) not in text]:
        body["notes"] = notes
    s = json.dumps(body, ensure_ascii=False, default=str)
    while len(s) > BODY_MAX and rows:  # 글자로 자르면 JSON이 깨진다: 뒤 행부터 뺀다
        rows = rows[: max(len(rows) * 3 // 4, len(rows) - 1)]
        body.update(rows=rows, rows_note=f"전체 {total}행 중 앞 {len(rows)}행만 보냄")
        s = json.dumps(body, ensure_ascii=False, default=str)
    if total > len(rows) and "rows_note" not in body:
        body["rows_note"] = f"전체 {total}행 중 앞 {len(rows)}행(화면도 같음)"
        s = json.dumps(body, ensure_ascii=False, default=str)
    return s


def _condition(h: dict[str, Any], db: Any) -> str:
    """그 턴에 무엇을 어떤 조건으로 봤는지 말로(대상·물질·기간). 도구 이름·칸 이름은 넘기지 않는다."""
    from app.tools.core import ITEM_LABEL

    a = h.get("args") or {}
    if db is not None and a.get("target"):
        from app import targets

        a = targets.named_args(db, a)
    who = a.get("name") or a.get("region") or ("전국" if a.get("scope") == "national" else "")
    codes = a.get("items") or [a.get("pollutant")]
    item = ITEM_LABEL.get(str(codes[0] or "").replace("dust", "tsp"), "") if len(codes) == 1 else ""  # 물질 전체는 적지 않는다
    when = h.get("period_label") or a.get("date") or ""
    got = " · ".join(str(x) for x in (who, item, when) if x)
    return f"[본 조건: {got}]\n" if got else ""


def history_lines(history: list[dict[str, Any]], n: int = HISTORY, db: Any = None) -> list[dict[str, Any]]:
    """직전 대화는 사실만: 사용자가 물은 말, 본 조건(대상·물질·기간), 답의 사실. 도구 이름·칸은 넘기지 않는다."""
    from app.guard import mask_pii

    hs = [h for h in history if isinstance(h, dict)]
    turns = [h["turn"] for h in hs if isinstance(h.get("turn"), int)]
    if turns and len(turns) == len(hs):  # 대화 안 턴 번호가 있으면 창의 시작을 20턴 단위로 맞춘다(한 턴씩 밀면 매번 캐시가 빗나간다)
        total = max(turns) + 1
        start = 0 if total <= n else -(-(total - n) // HISTORY_STEP) * HISTORY_STEP
        hs = [h for h in hs if h["turn"] >= start]
    else:
        hs = hs[-n:]
    msgs: list[dict[str, Any]] = []
    for h in hs:
        q, r = mask_pii(str(h.get("q") or ""))[:300], mask_pii(str(h.get("result") or ""))[:600]
        if q and r:
            msgs += [{"role": "user", "content": [{"text": q}]}, {"role": "assistant", "content": [{"text": _condition(h, db) + r}]}]
    return msgs


def _reply(x: dict[str, Any], text: str, error: bool = False) -> dict[str, Any]:
    return {"toolResult": {"toolUseId": x["toolUseId"], "content": [{"text": text}], **({"status": "error"} if error else {})}}


def _untold(inp: dict[str, Any], facts: str) -> list[str]:
    """no_lookup의 글에서 앞 대화·질문에 없는 숫자. 앞 답에 대한 말이 아니면 예시의 한 자리 수('1번 굴뚝')는 넘어간다."""
    bad = unsupported(str(inp.get("message") or ""), facts)
    return bad if inp.get("reason") == "about_previous" else [t for t in bad if not (t.isdigit() and len(t) == 1)]


def _filled_text(f: Any, body: str) -> str:
    """폼을 채운 뒤 이어 답할 때 처음 질문 뒤에 붙이는 사실."""
    lines = [f"[이미 답한 것] {f.said}"] if f.said else []
    if f.name:
        lines.append(f"[사용자가 이어서 정한 대상] {f.name}")
    return "\n".join([*lines, f"[그 대상·조건으로 조회한 결과. 아직 답하지 않았다] {body}",
                      "이 결과부터 처음 질문에서 아직 답하지 않은 것을 모두 답한다. 결과가 모자라면 정한 대상으로 도구를 더 부른다." + (" [이미 답한 것]은 되풀이하지 않는다." if f.said else "")])


def tidy(md: str) -> str:
    """좁고 투명한 대화창(폭 430px)에 맞춘 마크다운: 제목은 굵은 한 줄로, 가로줄은 빼고, 범위의 물결표는 –로(물결표 둘 사이가 취소선으로 그려진다). 글 내용은 바꾸지 않는다."""
    md = re.sub(r"^ {0,3}#{1,6}[ \t]+(.+?)[ \t#]*$", lambda m: f"**{m[1].replace('**', '')}**\n", md, flags=re.M)
    md = re.sub(r"^ {0,3}(?:-{3,}|\*{3,}|_{3,})[ \t]*$", "", md, flags=re.M)
    md = re.sub(r"(?<=\S)~(?=\S)", "–", md)
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def _call_text(x: dict[str, Any]) -> str:
    """흐름 표시: 어떤 도구를 어떤 조건으로 불렀나."""
    return f"{x['name']}(" + ", ".join(f"{k}={'·'.join(map(str, v)) if isinstance(v, list) else v}" for k, v in (x.get("input") or {}).items() if v != []) + ")"


def run(**kw: Any) -> dict[str, Any]:
    """답 글 뒤에, 폼·후보로 물을 것이 있으면 그 말을 붙인다. answered: 묻는 말을 뺀, 이미 답한 글."""
    out = _run(**kw)
    ask = out.get("form") or out.get("pick")
    if not ask:
        return out
    if out["status"] == "blocked":
        return {**out, "form": None, "pick": None}
    out["answered"] = out["text"]
    return {**out, "status": "form" if out.get("form") else "needs_input", "text": "\n\n".join(x for x in (out["text"], ask["message"]) if x)}


def _run(*, g_text: str, inp: Any, out: dict[str, Any], tr: Any, led: Any, db: Any, bedrock: Any, now: Any, favorites: list[str],
        docs: Any, guardrail: Any, model_id: str, t0: float, filled: Any = None) -> dict[str, Any]:
    from app import targets
    from app.chat import (
        CANNOT_TEXT,
        MODEL_DOWN,
        _converse,
        _cut,
        _pick_plan,
        _run_tool,
        _to_plan,
        _turns,
        time_budget_s,
    )
    from app.guard import mask_pii
    from app.tools.guards import LEAK_REPLY, leaks_prompt
    from app.tools.plan_call import Ctx
    from app.tools.render import render

    ctx = Ctx(db, now, favorites, recent=list(dict.fromkeys(str(t).split(":", 1)[0] for _r, t, _l in targets.refs(db, _turns(inp), inp.prev_target, inp.shown_targets))))
    when = f"지금: {now:%Y-%m-%d %H:%M}({'월화수목금토일'[now.weekday()]})"
    past = history_lines(inp.history, db=db)
    if past:  # 직전 대화 끝까지 캐시(같은 질문의 다음 호출, 5분 안의 다음 질문이 읽는다)
        past[-1] = {**past[-1], "content": [*past[-1]["content"], {"cachePoint": {"type": "default"}}]}
    messages = [*past, {"role": "user", "content": [{"text": f"{when}\n{g_text}"}]}]
    if len(messages) > 1 and messages[0]["role"] != "user":
        messages = messages[1:]
    tools = tool_specs()
    guide = "\n".join(t["toolSpec"]["description"] for t in tools)
    done: list[Any] = []
    past_text = [c["text"] for m in past for c in m["content"] if "text" in c]
    facts: list[str] = [when, g_text, SYSTEM, *past_text[-6:]]  # 최근 세 턴의 값은 '아까보다'처럼 다시 말할 수 있다
    errors: list[str] = []  # 조회하지 못한 이유(마지막까지 결과가 없으면 이것이 답이다)
    redo: list[dict[str, Any]] = []  # 다시 쓰게 한 글과 그 이유
    todo: set[str] = set()  # 질문이 함께 물은 것(ASKED)과 그중 조회한 것
    covered: set[str] = set()

    def left() -> list[str]:
        return [k for k in ASKED if k in todo - covered]

    looked: list[str] = []  # 이번 질문에서 조회한 결과(답만 쓰는 호출에 넘긴다)
    answer, n_tools, said_without, rewritten, shortened = "", 0, False, False, False

    def take(res: Any, said: str, plan: dict[str, Any] | None) -> str:
        """결과 하나를 화면(out)·대조(facts)에 넣고 모델이 볼 글을 돌려준다."""
        must = must_say(res.to_dict())  # 행을 줄이기 전에
        if len(res.rows or []) > SHOW_ROWS:  # 화면과 모델이 같은 행을 본다
            res.summary = {**(res.summary or {}), "n_rows_total": (res.summary or {}).get("n_rows_total") or len(res.rows)}
            res.notices.append(f"전체 {res.summary['n_rows_total']}행 중 앞 {SHOW_ROWS}행만 보입니다.")
            res.rows = res.rows[:SHOW_ROWS]
        done.append(res)
        out["results"].append(res.to_dict())
        out.setdefault("plans", []).append(plan)
        facts.append(_for_model(res, said, must))
        return facts[-1]

    if filled is not None:  # 폼을 채운 뒤: 처음 질문 + 채운 결과로 시작한다
        out["plan"] = {"card": filled.plan["tool"], "args": filled.plan["args"]}
        more = _filled_text(filled, take(filled.result, render(filled.result), filled.plan))
        facts.append(more)
        looked.append(more)
        messages[-1] = {"role": "user", "content": [{"text": f"{when}\n{g_text}\n\n{more}"}]}
    for turn in range(MAX_TURNS):
        spent = time.perf_counter() - t0
        late = turn > 0 and spent > time_budget_s()
        if late and (not done or spent > time_budget_s() + WRITE_GRACE_S):
            tr.add("code", "시간 상한", "모델을 더 부르지 않음")
            break
        last = late or turn == MAX_TURNS - 1  # 이 뒤로는 모델을 부르지 않는다
        use, must = tools, turn == 0 and filled is None or bool(left())  # 남은 것이 있으면 답하기 전에 조회하게 한다
        if done and (last or n_tools >= MAX_TOOLS):  # 조회를 더 할 수 없는 호출: 도구를 빼고 답만 쓰게 한다(12-10: 마지막 호출까지 조회만 해 답 글이 없었다)
            use, must = [], False
            tr.add("code", "답 쓰기", "시간 상한" if late else "조회 끝")
            messages = [*[{**m, "content": [c for c in m["content"] if "cachePoint" not in c]} for m in past],
                        {"role": "user", "content": [{"text": "\n\n".join([f"{when}\n{g_text}", *looked, WRITE_NOW])}]}, *redo]
        t1 = time.perf_counter()
        try:
            try:
                resp = _converse(bedrock, model_id, SYSTEM, messages, use, must_use_tool=must, max_tokens=ANSWER_TOKENS)
            except Exception as e:  # noqa: BLE001 대화 캐시 지점이 거부되면 빼고 한 번 더
                if "cache" not in str(e).lower():
                    raise
                messages = [{**m, "content": [c for c in m["content"] if "cachePoint" not in c]} for m in messages]
                resp = _converse(bedrock, model_id, SYSTEM, messages, use, must_use_tool=must, max_tokens=ANSWER_TOKENS)
        except Exception as e:  # noqa: BLE001
            out["model_down"] = type(e).__name__
            tr.add("bedrock", f"모델 {turn + 1}", f"실패({type(e).__name__})")
            break
        u = resp.get("usage", {})
        led.tokens_in += int(u.get("inputTokens", 0))
        led.tokens_cache += int(u.get("cacheReadInputTokens", 0))
        led.tokens_out += int(u.get("outputTokens", 0))
        parts = resp["output"]["message"]["content"]
        text = " ".join(p["text"] for p in parts if "text" in p).strip()
        uses = [p["toolUse"] for p in parts if "toolUse" in p]
        cut = resp.get("stopReason") == "max_tokens"
        if cut:
            tr.add("code", "답 길이", f"{ANSWER_TOKENS}토큰에서 끊김")
        shown = "; ".join(_call_text(x) for x in uses) or "답 글"
        led.calls.append({"n": turn + 1, "purpose": "loop", "tools": [{"tool": x["name"], "args": x.get("input") or {}} for x in uses], "text": _cut(mask_pii(text), 300),
                          "usage": {"in": int(u.get("inputTokens", 0)), "cache_read": int(u.get("cacheReadInputTokens", 0)), "cache_write": int(u.get("cacheWriteInputTokens", 0)),
                                    "out": int(u.get("outputTokens", 0))}})
        tr.add("bedrock", f"모델 {turn + 1}", f"{shown} · {int((time.perf_counter() - t1) * 1000)}ms · 입력 {u.get('inputTokens', '?')}(캐시 {u.get('cacheReadInputTokens', 0)})")
        if cut and (uses or not shortened and not last):  # 끊긴 글·끊긴 도구 칸은 쓰지 않는다
            shortened = True
            redo = [{"role": "assistant", "content": [{"text": text or "(끊김)"}]},
                         {"role": "user", "content": [{"text": "[답 검사] 글이 길어 끊겼다. " + ("도구를 나눠 다시 부른다." if uses else "물은 것마다 핵심만 남겨 절반 길이로 처음부터 다시 쓴다. 목록은 앞 5개만 쓰고 전체 개수를 적는다. 검사 이야기는 하지 않는다.")}]}]
            messages += redo
            redo = [] if uses else redo
            continue
        if not uses:
            if cut:  # 다시 써도 끊겼다: 온전한 줄까지만
                text = text.rpartition("\n")[0].rstrip()
                text += "\n\n답이 길어 여기까지 적었습니다. 나머지는 아래 표를 보시거나 나눠서 물어 주십시오." if text else ""
            bad = unsupported(text, "\n".join(facts))
            if text and bad and not rewritten and not last:
                rewritten = True
                tr.add("code", "답 검사", f"결과에 없는 숫자 {', '.join(bad[:5])} → 다시 쓰게 함")
                redo = [{"role": "assistant", "content": [{"text": text}]},
                        {"role": "user", "content": [{"text": f"[답 검사] 조회 결과에 없는 숫자가 있다: {', '.join(bad[:5])}. 결과에 있는 숫자만 써서 처음 질문의 답을 다시 쓴다. 검사 이야기는 하지 않는다."}]}]
                messages += redo
                continue
            answer = text
            break
        if len(uses) == 1 and uses[0]["name"] == "no_lookup" and not _asks_target(uses[0]) and not left():
            msg = str((uses[0].get("input") or {}).get("message") or "").strip()
            bad = _untold(uses[0].get("input") or {}, "\n".join([*facts, *past_text, guide]))
            if msg and not bad:
                answer, said_without = msg, True
                tr.add("code", "조회 없이 답", str((uses[0].get("input") or {}).get("reason") or "-"))
                break
        messages.append({"role": "assistant", "content": parts})
        results, redo = [], []
        todo |= {k for x in uses if isinstance(v := (x.get("input") or {}).get("asked"), list) for k in v if k in ASKED}
        for x in uses:
            if x["name"] == "no_lookup" and not _asks_target(x):
                results.append(_reply(x, "조회하지 않은 숫자가 있거나 message가 비었다. 해당하는 조회 도구를 부른다." if len(uses) == 1 else "다른 도구와 함께 쓰지 않는다. 조회 결과로 답한다.", error=True))
                continue
            if n_tools >= MAX_TOOLS:
                results.append(_reply(x, TOO_MANY, error=True))
                continue
            try:
                calls = inner_calls(x["name"], x.get("input") or {})
            except BadCall as e:
                tr.add("code", "칸 검사", f"{x['name']}: {e}")
                results.append(_reply(x, str(e), error=True))
                continue
            kind = covers(x["name"], x.get("input") or {})
            if kind not in (rest := left()) and n_tools + len(rest) >= MAX_TOOLS:  # 곳마다 조회하다 한도를 다 써 예측·법령을 못 봤다(12-10)
                results.append(_reply(x, RESERVED, error=True))
                continue
            n_tools += 1
            bodies, failed = [], 0
            for tool, args in calls:
                asked = out.get("form"), out.get("pick")  # 화면은 한 번에 하나만 묻는다: 먼저 나온 것을 남기고, 다음 것은 채운 뒤에 묻는다
                res = _run_tool(tool, args, inp, ctx, tr, out, docs=docs, guardrail=guardrail, question=args["query"] if tool == "search_law" else g_text)  # 법령은 법령 부분만 묻는다(굴뚝 순위까지 법령에서 찾았다)
                if res is None or (res.status == "needs_input" and res.needs):
                    if any(asked):
                        out["form"], out["pick"] = asked
                    elif res is not None:  # 이름 후보를 고르게 한다
                        np_ = getattr(res, "_plan", None) or {"tool": tool, "args": args}
                        out["pick"] = {"plan": _pick_plan(_to_plan(np_["tool"], np_["args"])), "message": res.needs["message"], "options": res.needs["options"]}
                    bodies.append(ASKING)
                    continue
                said = render(res)
                if res.status == "error":  # 모델이 이유를 보고 고쳐 부른다. 화면에는 결과로 내지 않는다
                    failed += 1
                    if tool == "search_law":  # 늦거나 끊긴 법령 검색을 다시 기다리지 않는다
                        covered.add("law")
                        said += " 다시 부르지 않는다. 나머지로 답하고 법령은 이번에 확인하지 못했다고 적는다."
                    errors.append(said)
                    facts.append(said)
                    bodies.append(said)
                    continue
                bodies.append(take(res, said, getattr(res, "_plan", None)))
                if out["plan"] is None:
                    out["plan"] = _to_plan(tool, args)
            results.append(_reply(x, "\n".join(bodies), error=failed == len(calls)))
            if kind and failed < len(calls):
                covered.add(kind)
            looked.append("[조회 결과] " + "\n".join(bodies))
        if (out.get("form") or out.get("pick")) and not done:  # 물을 것뿐이다: 모델을 더 부르지 않는다. 남은 부분은 채운 뒤 처음 질문으로 이어 답한다
            break
        if (rest := left()) and not (out.get("form") or out.get("pick")):
            tr.add("code", "남은 조회", "·".join(ASKED[k].split("(")[0] for k in rest))
            results.append({"text": f"[아직 조회하지 않은 것] {', '.join(ASKED[k] for k in rest)}. 답하기 전에 모두 조회한다. 여러 곳이면 첫 곳만 본다."})
        elif rest:  # 화면이 대상을 묻고 있다: 남은 것은 채운 뒤에
            todo.clear()
        messages.append({"role": "user", "content": results})
        if last:
            tr.add("code", "반복 한도", f"모델 {turn + 1}회")
            break

    code_text = "\n\n".join(dict.fromkeys(render(r) for r in done)) or "\n".join(dict.fromkeys(errors))
    out["result"] = out["results"][0] if out["results"] else None
    if (out.get("form") or out.get("pick")) and not done:
        return {**out, "text": ""}  # 묻는 말은 run이 붙인다
    if not answer:
        if code_text:
            out["status"] = "partial" if out.get("model_down") else "ok"
            return {**out, "text": code_text}
        out["status"] = "unavailable" if out.get("model_down") else "apology"
        return {**out, "text": MODEL_DOWN if out.get("model_down") else CANNOT_TEXT["unclear"]}
    bad = [] if said_without else unsupported(answer, "\n".join(facts))  # no_lookup은 위에서 앞 대화 전체와 대조했다
    problem = f"결과에 없는 숫자 {', '.join(bad[:5])}" if bad else None
    if problem:
        tr.add("code", "답 검사", f"{problem} → 코드 문장으로")
        answer = code_text or CANNOT_TEXT["unclear"]
    else:
        tr.add("code", "답 검사", "통과" if done else "도구 없이 쓴 글")
    if leaks_prompt(answer, f"{SYSTEM}\n{guide}"):
        tr.add("code", "출력 검사", "시스템 프롬프트를 옮긴 글을 막음")
        return {**out, "status": "blocked", "text": LEAK_REPLY}
    if not done and guardrail is not None:
        try:
            r3 = guardrail.check("OUTPUT", answer)
            answer = r3.text_out
            tr.add("guardrail", "가드레일 출력", "차단" if r3.blocked else "통과")
        except Exception as e:  # noqa: BLE001
            tr.add("guardrail", "가드레일 출력", f"호출 실패({type(e).__name__})")
    out["status"] = "ok"
    out["answer_by"] = "model"
    out["text"] = tidy(answer)
    return out
