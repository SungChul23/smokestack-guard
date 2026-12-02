"""현상별 변형 세트(12-02): 규칙을 정하기 전에 '얼마나 흔들리는지' 재는 질문들. 정답 통과/실패가 아니라 모델이 무엇을 골랐는지 분류해서 본다.

  python scripts/eval_toolcall/phen_cases.py scripts/eval_toolcall/generated/phen.json
  → 문항마다 meta.kind (ref | pct | scope) 와 meta.ctx 가 있다. 분석은 phen_report.py.

세 현상
- ref  : '아까 그 굴뚝'류. 선택이 새로 고름 / 그대로 / 직전 대화만. 고른 대상이 직전 대화인지, 화면 선택인지, 폼인지.
- pct  : '기준 N% 넘은 곳'류. near만 / exceed만 / 둘 다 / 그 밖.
- scope: 범위 말이 없는 목록 질문 + 화면 선택(사업장·굴뚝·없음). 전국 / 선택 / 폼.
"""

from __future__ import annotations

import json
import sys

from cases import PREV_VALUE
from gen_cases import SEL, SEL_NEW

SITE_SEL = "S-OIL온산공장(사업장)"
SITE_SEL_NEW = SITE_SEL + " · 직전 질문 뒤에 새로 고름"


def mk(i, kind, q, ctx, sel, prev, extra=None):
    return {"id": f"P{i:03d}", "group": f"{kind}:{ctx}", "q": q, "ctx": {"selected": sel, "favorites": [], "prev": prev}, "ok": [], "forbid": {}, "no_text": [],
            "meta": {"kind": kind, "ctx": ctx, **(extra or {})}}


def build() -> list[dict]:
    out: list[dict] = []
    i = 0
    # ── ref ──
    back = ["아까 그 굴뚝", "방금 본 굴뚝", "조금 전 그 굴뚝", "아까 물어본 굴뚝", "아까 말한 거기", "아까 그거"]
    deictic = ["그 굴뚝", "그거", "거기", "그럼 그 굴뚝"]
    acts = ["24시간 추이 보여줘", "허용기준까지 얼마나 남았어"]
    ctxs = [("new+prev", SEL_NEW, PREV_VALUE), ("same+prev", SEL, PREV_VALUE), ("new+noprev", SEL_NEW, None)]
    for kind_ref, words in (("back", back), ("deictic", deictic)):
        for w in words:
            for a in acts:
                for cname, sel, prev in ctxs:
                    i += 1
                    out.append(mk(i, "ref", f"{w} {a}", cname, sel, prev, {"word": kind_ref}))
    # ── pct ──
    tmpl = ["기준 {n}% 넘은 곳", "허용기준의 {n}% 이상인 굴뚝", "{n}% 넘는 곳 있어?", "기준 대비 {n}% 이상 나온 굴뚝", "{n}퍼센트 넘은 굴뚝 보여줘"]
    for t in tmpl:
        for n in (50, 80, 90):
            for per in ("지금", "어제"):
                i += 1
                out.append(mk(i, "pct", f"{per} {t.format(n=n)}", "none", None, None, {"n": n}))
    # ── scope ──
    qs = ["초과한 곳 있어?", "값이 안 들어오는 굴뚝 알려줘", "NOx 순위 보여줘", "오늘 제일 높은 곳", "기준에 가까운 굴뚝", "어제 수신률 낮은 곳"]
    for q in qs:
        for cname, sel in (("site", SITE_SEL), ("stack", SEL), ("none", None)):
            i += 1
            out.append(mk(i, "scope", q, cname, sel, None))
    return out


if __name__ == "__main__":
    cases = build()
    from pathlib import Path

    Path(sys.argv[1]).parent.mkdir(parents=True, exist_ok=True)
    Path(sys.argv[1]).write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter

    print(len(cases), dict(Counter(c["meta"]["kind"] for c in cases)))
