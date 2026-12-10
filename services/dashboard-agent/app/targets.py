"""대화에서 '무엇을 가리키나'를 정하는 곳(2026-12-04, 흩어져 있던 것을 한 곳으로 모음).

대상 id 모양: 굴뚝 '사업장id:굴뚝번호'(겹치는 번호는 화면과 같은 '15-2'), 사업장 'site_id'.
원칙
- 모델에게는 id가 아니라 **정식 이름**을 보인다(굴뚝: '사업장 굴뚝 번호', 사업장: '사업장(사업장)').
- 모델에게 보인 이름과 id의 짝(Known)을 기억했다가, 모델이 그 이름을 그대로 쓰면 이름 해석 없이 그 id로 실행한다(정확 매칭).
- 짝에 없는 이름만 이름 해석(plan_call.resolve_scope)으로 간다. 모호하면 그쪽이 후보로 되묻는다.
- 화면 선택은 쓰지 않는다(spec 325).

쓰는 곳: chat(맥락 만들기·실행 전 대상 고정), conversation_store(기록의 목록 이름·턴이 실행한 대상·다시 본 표).
여러 단계·여러 에이전트로 늘릴 때도 단계 사이 대상은 이 모듈의 id·Known으로 넘긴다(이름을 다시 해석하지 않게).
"""

from __future__ import annotations

import re
from typing import Any

from app.tools.core import stack_refs, target_of


def norm(name: Any) -> str:
    """이름 비교용(띄어쓰기 무시). '사업장 N번 굴뚝'은 정식 이름 '사업장 굴뚝 N'과 같게 본다(12-07: 화면 입력칸 미리 쓰기를 'N번 굴뚝' 꼴로)."""
    t = "".join(str(name or "").split())
    return re.sub(r"(\d{1,3}(?:-\d{1,2})?)번굴뚝$", r"굴뚝\1", t)


def _site_name(db: Any, site_id: str) -> str:
    rows = db.query("SELECT display_name FROM ref.site WHERE site_id = %s", [site_id])
    return rows[0]["display_name"] if rows else ""


def label_of(db: Any, target: str | None) -> str | None:
    """대상 id → 보이는 이름(굴뚝 '○○ 굴뚝 1-2', 사업장 '○○(사업장)'). 없거나 DB에 없으면 None."""
    if not target:
        return None
    sid, _, code = str(target).partition(":")
    name = _site_name(db, sid)
    if not name:
        return None
    return f"{name} 굴뚝 {code}" if code else f"{name}(사업장)"


def name_of(db: Any, target: str) -> str | None:
    """모델이 name 칸에 그대로 쓸 이름(사업장은 '(사업장)' 표시 없이)."""
    return label_of(db, target) if ":" in str(target) else (_site_name(db, str(target)) or None)


def named_args(db: Any, args: dict[str, Any]) -> dict[str, Any]:
    """기록의 호출 칸에 남은 대상 id(target)를 이름으로 바꿔 모델에게 보인다('그럼 SOx는?'이 이름으로 이어 받게)."""
    target = str(args.get("target") or "")
    if not target:
        return args
    out = {k: v for k, v in args.items() if k != "target"}
    name = name_of(db, target)
    if name:
        out["scope"] = "stack_named" if ":" in target else "site_named"
        out["name"] = name
    return out


class Known(dict):
    """모델에게 보인 이름 → 대상 id. 이 짝에 있는 이름을 모델이 그대로 쓰면 정확히 그 대상이다."""

    def add(self, name: Any, target: str | None) -> None:
        if name and target:
            self[norm(name)] = str(target)

    def lookup(self, name: Any) -> str | None:
        return self.get(norm(name)) if name else None

    @classmethod
    def build(cls, db: Any, history: list, prev_target: tuple[str, str] | None = None, extra: dict[str, str] | None = None) -> Known:
        """직전 대화의 호출 대상(target)과 기록의 '보여 준 대상'(shown_targets), 서버 기록의 [직전 대상], 다시 본 표의 짝.
        번호표(T1·T2…, refs)도 짝에 넣는다: 모델이 name에 번호만 써도 그 대상이다(12-05: 이름을 바꿔 써서 짝이 안 맞던 것)."""
        k = cls()
        for ref, target, _label in refs(db, history, prev_target, extra):
            k[norm(ref)] = target
            k[norm(ref).lower()] = target
        for h in history or []:
            if not isinstance(h, dict):
                continue
            k.update(h.get("shown_targets") or {})
            target = str((h.get("args") or {}).get("target") or "")
            if target:
                k.add(name_of(db, target), target)
                k.add(label_of(db, target), target)
        if prev_target:
            k.add(prev_target[1], prev_target[0])
        k.update(extra or {})
        return k


REFS_MAX = 20


def refs(db: Any, history: list, prev_target: tuple[str, str] | None = None, extra: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
    """대화에 나온 대상의 번호표 [(T1, 대상 id, 정식 이름)]: 오래된 것부터(직전 대화의 호출 대상·보여 준 대상 → 다시 본 표·본 순서 → 직전 대상).
    같은 입력이면 같은 번호다(맥락에 보이는 번호와 실행 때 찾는 번호가 같아야 한다). 많으면 최근 REFS_MAX개."""
    ids: list[str] = []
    for h in history or []:
        if not isinstance(h, dict):
            continue
        t = str((h.get("args") or {}).get("target") or "")
        ids += [t] if t else []
        ids += [str(v) for v in (h.get("shown_targets") or {}).values() if v]
    ids += [str(v) for v in (extra or {}).values() if v]
    if prev_target:
        ids.append(str(prev_target[0]))
    uniq = list(dict.fromkeys(i for i in ids if i))[-REFS_MAX:]
    out = []
    for i, t in enumerate(uniq, 1):
        label = label_of(db, t)
        if label:
            out.append((f"T{i}", t, label))
    return out


def refs_line(db: Any, history: list, prev_target: tuple[str, str] | None = None, extra: dict[str, str] | None = None) -> str:
    """모델 맥락의 [대상 번호] 한 줄. 대상이 없으면 빈 글."""
    rs = refs(db, history, prev_target, extra)
    if not rs:
        return ""
    last = str(prev_target[0]) if prev_target else ""
    body = " / ".join(f"{r} {label}" + (" (직전)" if t == last else "") for r, t, label in rs)
    return f"[대상 번호] 대화에 나온 대상을 가리키면 name에 번호만 쓴다(예: T1). {body}"


def pin(args: dict[str, Any], known: Known) -> str | None:
    """모델의 호출 칸에 보인 이름이 있으면 그 대상 id로 고정한다(args를 고친다). 고정한 id를 돌려준다.
    사업장 id인데 굴뚝이 필요한 도구면 그 사업장의 굴뚝 후보를 묻게 된다(stack_selected + 사업장 id)."""
    scope = args.get("scope")
    if scope not in ("stack_named", "site_named") or not str(args.get("name") or "").strip():
        return None
    exact = known.lookup(args["name"])
    if not exact:
        return None
    args.pop("name", None)
    args.update(scope="site_selected" if ":" not in exact and scope == "site_named" else "stack_selected", target=exact)
    return exact


def row_target(refs: dict[str, tuple[str, str]], row: dict) -> tuple[str, str | None]:
    """결과 표의 한 행 → (정식 이름, 대상 id). 굴뚝 행은 stack_key, 사업장 행은 site_id. 굴뚝·사업장이 아닌 행은 ('', None). refs: 표 전체로 한 번 부른 core.stack_refs."""
    key = str(row.get("stack_key") or "")
    if "|" in key:
        if key in refs:
            return refs[key]
    site = str(row.get("site_id") or "")
    label = str(row.get("subject") or row.get("display_name") or row.get("stack") or "")[:60]
    return label, (site or None) if label else None


def canonical_shown(db: Any, ev: dict) -> tuple[dict, Known]:
    """답 근거의 '보여 준 대상' 이름을 고유 id로 다시 만든 정식 이름으로 바꾸고 짝(Known)을 돌려준다(표 행 이름은 '굴뚝 1'처럼 짧거나 겹친다)."""
    known = Known()
    parts = ev.get("parts") or []
    refs = stack_refs(db, [sid for s in [*(ev.get("shown") or []), *(x for p in parts for x in p.get("shown") or [])] if "|" in (sid := str(s.get("id") or ""))])

    def fix(items: list[dict]) -> list[dict]:
        out = []
        for s in items or []:
            sid = str(s.get("id") or "")
            label, target = refs.get(sid, (None, None)) if "|" in sid else (None, sid or None)
            if label:
                s = {**s, "label": label}
            if target and s.get("label"):
                known.add(s["label"], target)
            out.append(s)
        return out

    ev = {**ev, "shown": fix(ev.get("shown") or [])}
    if ev.get("parts"):
        ev["parts"] = [{**p, "shown": fix(p.get("shown") or [])} for p in ev["parts"]]
    return ev, known


def turn_target(db: Any, ev: dict, want: str | None, now: Any = None) -> dict | None:
    """이 턴이 대상 하나를 실행했으면 {id, label}(대화 상태의 [직전 대상]·본 순서). 기록에 실행한 id(target)가 있으면 그것,
    없으면 이름을 실행 때와 같은 해석으로 푼다. 표시 이름은 결과 제목이 아니라 대상 이름으로 통일한다."""
    from datetime import datetime

    from app.tools.core import Scope
    from app.tools.plan_call import Ctx, resolve_scope

    plan = ev.get("plan") or {}
    args = plan.get("args") or {}
    res = ev.get("result") or {}
    scope = str(args.get("scope") or "")
    if scope in ("stack_named", "stack_selected"):
        want = "stack"  # 실행한 범위가 굴뚝 하나면 굴뚝(12-05: 판정 도구는 want=site라 굴뚝을 사업장으로 남겼다)
    elif scope in ("site_named", "site_selected") and want in ("any", "site"):
        want = "site"
    if res.get("status") not in ("ok", "empty") or want not in ("stack", "site"):
        return None
    target = str(args.get("target") or "")
    if not target and args.get("name"):
        r = resolve_scope(Ctx(db, now or datetime.now(), []), {"scope": "stack_named" if want == "stack" else "site_named", "name": str(args["name"])},
                          str(plan.get("card") or ""), want=want)
        if isinstance(r, Scope):
            target = (target_of(db, r.stack_key) if r.stack_key else (r.site_ids[0] if r.site_ids else "")) or ""
    if target:
        return {"id": target, "label": label_of(db, target) or res.get("title") or target}
    if args.get("name"):
        return {"id": None, "label": str(args["name"])}
    return None


__all__ = ["Known", "canonical_shown", "label_of", "name_of", "named_args", "norm", "pin", "row_target", "turn_target"]
