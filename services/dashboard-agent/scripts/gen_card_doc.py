"""카탈로그(app/catalog/cards.json)에서 사람이 읽는 현황 문서와 화면 시험용 계획(card_plans.json)을 만든다.

    python scripts/gen_card_doc.py <현황 문서.md> <card_plans.json>

손으로 고치지 않는다: 카탈로그를 고치고 다시 만든다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.tools import catalog as C  # noqa: E402
from app.tools.law_cards import ALLOWED as LAW  # noqa: E402
from app.tools.llm_schema import DEFAULTS  # noqa: E402
from app.tools.plan_call import CARD_ONLY, HANDLERS  # noqa: E402

ENGINE = {"db": "DB 조회", "law_fixed": "고정 답", "law_search": "문서 검색 + AI 요약"}
STATE = {"ready": "준비됨", "waiting": "대기"}


def tools_of(card: dict) -> list[str]:
    r = card.get("route")
    if not r:
        return [card["tool"]] if card.get("tool") else []
    out = [h["tool"] for h in r["to"].values()]
    if card["tool"] not in out:
        out.insert(0, card["tool"])
    return list(dict.fromkeys(out))


def tool_note(t: str) -> str:
    if t in HANDLERS:
        return f"`{t}`(모델 도구)"
    if t in CARD_ONLY:
        return f"`{t}`(카드 전용)"
    if t in LAW:
        return f"`{t}`(법령)"
    return f"`{t}`(?)"


def slot_text(cat: C.Catalog, card: dict) -> str:
    parts = []
    for cs in card["slots"]:
        d = C.slot_def(cat, cs)
        s = d["label"]
        if "default" in cs and cs["default"] not in ("", None):
            label = next((c["label"] for c in C.choices_of(cat, cs) if c["id"] == str(cs["default"])), cs["default"])
            s += f"={label}"
        if cs.get("visibleWhen"):
            s += "†"
        parts.append(s)
    return ", ".join(parts) or "(없음)"


def doc(cat: C.Catalog) -> str:
    cards = list(cat.cards.values())
    ready = [c for c in cards if c["readiness"] == "ready"]
    llm = [c for c in ready if c["engine"] == "law_search"]
    L = [
        "# 카드 질문 현황",
        "",
        f"카탈로그 {cat.version} · 카드 {len(cards)}개(준비됨 {len(ready)}, 대기 {len(cards) - len(ready)}) · "
        f"AI를 부르는 카드 {len(llm)}개({', '.join(c['title'] for c in llm)})",
        "",
        "> 이 문서는 `scripts/gen_card_doc.py`가 `app/catalog/cards.json`에서 만든다. 손으로 고치지 않는다.",
        "",
        "## 대분류: 관제 담당자가 하는 일 순서",
        "",
        "| 대분류 | 언제 | 하는 일 | 준비됨/전체 |",
        "|---|---|---|---|",
    ]
    for g in cat.categories:
        cs = [c for c in cards if c["category"] == g["id"]]
        L.append(f"| {g['title']} | {g.get('when', '')} | {g['lead']} | {sum(c['readiness'] == 'ready' for c in cs)}/{len(cs)} |")
    for g in cat.categories:
        L += ["", f"## {g['title']}", "", "| 카드 | 하는 일 | 상태 | 엔진 | 도구 | 폼 칸(=기본값, †조건부) |", "|---|---|---|---|---|---|"]
        for c in (c for c in cards if c["category"] == g["id"]):
            state = STATE[c["readiness"]] + (f"({c['waitFor']})" if c.get("waitFor") else "")
            tools = " · ".join(tool_note(t) for t in tools_of(c)) or "-"
            route = f"<br>갈래: {C.slot_def(cat, {'slot': c['route']['by']})['label']}" if c.get("route") else ""
            note = f"<br>※ {c['note']}" if c.get("note") else ""
            L.append(f"| **{c['title']}** `{c['id']}` | {c['job']}{note} | {state} | {ENGINE[c['engine']]} | {tools}{route} | {slot_text(cat, c)} |")
    L += ["", "## 채팅 첫 화면 카드 후보(상황에 맞는 3장)", "", "| 제목 | 카드 | 상황 | 숫자 | 칸 |", "|---|---|---|---|---|"]
    for p in cat.starters:
        L.append(f"| {p['title']} | `{p['card']}` | {json.dumps(p.get('when', {}), ensure_ascii=False)}{' · 즐겨찾기 필요' if p.get('needs') else ''} | {p.get('count') or '-'} | {json.dumps(p['args'], ensure_ascii=False)} |")
    L += ["", "## 상세 서랍 카드(굴뚝 상태별 1장)", "", "| 상태 | 제목 | 카드 | 칸 |", "|---|---|---|---|"]
    for state, p in cat.drawer.items():
        L.append(f"| {state} | {p['title']} | `{p['card']}` | {json.dumps(p['args'], ensure_ascii=False)} |")
    L += ["", "## 꼬리물기(답 아래 다음 카드 1장)", "", "| 방금 카드 | 조건 | 다음 카드 | 대상 | 이유 |", "|---|---|---|---|---|"]
    for card_id, rules in cat.next_rules.items():
        for r in rules:
            L.append(f"| `{card_id}` | {json.dumps(r.get('if', {}), ensure_ascii=False) or '-'} | `{r['card']}` {json.dumps(r.get('args', {}), ensure_ascii=False)} | {r.get('target') or '-'} | {r.get('reason', '')} |")
    L += ["", "## 예전 카드 id → 새 카드(별칭)", "", "저장된 계획과 모델의 `request_form`(도구 이름으로 카드를 고른다)이 그대로 열린다.", "", "| 예전 id | 새 카드 | 고정 칸 |", "|---|---|---|"]
    for old, a in cat.aliases.items():
        fixed = {**a.get("args", {}), **({"이름 바꿈": a["rename"]} if a.get("rename") else {})}
        L.append(f"| `{old}` | `{a['card']}` | {json.dumps(fixed, ensure_ascii=False) if fixed else '-'} |")
    reach = {t for c in cards for t in tools_of(c)}
    L += ["", "## 맞춰 볼 것", "",
          f"- 카드에서 부를 수 없는 도구: {', '.join(sorted((set(HANDLERS) | set(CARD_ONLY) | set(LAW)) - reach)) or '없음'} (why_empty는 모델 전용, gaps와 같은 함수)",
          f"- 모델 도구 {len(HANDLERS)}개의 기본값(llm_schema.DEFAULTS)과 카드 기본값: tests/test_catalog.py가 맞춰 봄 ({len(DEFAULTS)}개 도구)",
          "- 범위(scope) 기본값은 일부러 다르다: 카드는 '선택한 굴뚝·사업장', 모델은 화면 선택을 보지 않는다.", ""]
    return "\n".join(L)


def plans(cat: C.Catalog) -> list[dict]:
    """준비된 카드마다 기본값으로 만든 계획 하나(화면 시험·서버 시험이 같이 쓴다)."""
    dummy = {"text": "가나", "date": "2026-11-30", "datetime": "2026-11-30T10:00"}
    out = []
    for c in cat.cards.values():
        if c["readiness"] != "ready":
            continue
        a = C.with_defaults(c, {})
        for cs in C.visible_slots(c, a):
            if cs["slot"] not in a and cs.get("required") and cat.slots[cs["slot"]]["type"] in dummy:
                a[cs["slot"]] = "별표 8" if cs["slot"] == "ref" else dummy[cat.slots[cs["slot"]]["type"]]
        if a.get("scope") == "stack_selected":
            a["target"] = "S1:1"
        if a.get("scope") == "site_selected":
            a["target"] = "S1"
        assert C.prepare({"card": c["id"], "args": a}, cat).status == "ok", c["id"]
        out.append({"card": c["id"], "version": cat.version, "args": a})
    return out


if __name__ == "__main__":
    cat = C.load()
    Path(sys.argv[1]).write_text(doc(cat), encoding="utf-8")
    Path(sys.argv[2]).write_text(json.dumps(plans(cat), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"catalog {cat.version}: {sys.argv[1]}, {sys.argv[2]}")
