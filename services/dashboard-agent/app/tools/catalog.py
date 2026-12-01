"""카드 카탈로그(app/catalog/cards.json)를 읽고, 화면이 보낸 카드 계획을 서버에서 다시 검사해 '어느 도구를 어떤 칸으로 부를지'로 바꾼다.

화면(web-v2 agent/cards/plan.ts)이 같은 파일의 복사본으로 같은 검사를 한다. 서버가 다시 하는 이유:
- 화면 검사는 우회할 수 있다(직접 요청, 오래된 화면, 저장된 계획).
- 화면과 서버의 카탈로그가 어긋나면(배포 사이) 조용히 다른 답을 하지 않고 이유를 말해야 한다.

모델은 쓰지 않는다. 결과는 Prepared 하나: 실행할 도구와 칸, 또는 사람이 읽는 문제 목록.
"""

from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).resolve().parents[1] / "catalog" / "cards.json"
SYSTEM_ARGS = frozenset({"target"})  # 시스템이 넣는 칸(지도에서 고른 대상, 후보 중 고른 대상의 식별자)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def time30_choices(edge: str) -> list[dict]:
    """30분 칸 경계. 시작은 00:00~23:30, 끝은 00:30~24:00."""
    marks = [f"{h:02d}:{m:02d}" for h, m in itertools.product(range(24), (0, 30))] + ["24:00"]
    picked = marks[:-1] if edge == "from" else marks[1:]
    return [{"id": t, "label": t} for t in picked]


@dataclass(frozen=True)
class Catalog:
    version: str
    slots: dict[str, dict]
    categories: list[dict]
    cards: dict[str, dict]
    presets: list[dict]
    drawer_actions: list[dict]
    aliases: dict[str, dict]


@lru_cache(maxsize=1)
def load(path: str | None = None) -> Catalog:
    raw = json.loads(Path(path or CATALOG_PATH).read_text(encoding="utf-8"))
    return Catalog(
        version=raw["version"],
        slots=raw["slots"],
        categories=raw["categories"],
        cards={c["id"]: c for c in raw["cards"]},
        presets=raw.get("presets", []),
        drawer_actions=raw.get("drawerActions", []),
        aliases={k: v for k, v in raw.get("aliases", {}).items() if not k.startswith("$")},
    )


# ── 칸 ───────────────────────────────────────────────────────
def slot_def(cat: Catalog, cs: dict) -> dict:
    base = cat.slots[cs["slot"]]
    return {**base, "label": cs.get("label") or base["label"]}


def choices_of(cat: Catalog, cs: dict) -> list[dict]:
    """이 카드에서 이 칸이 고를 수 있는 선택지(ready=false 포함: 보이되 고를 수 없다)."""
    base = cat.slots[cs["slot"]]
    if base["type"] == "time30":
        return time30_choices(base.get("edge", "from"))
    all_ = cs.get("choices") or base.get("choices") or []
    if cs.get("only"):
        by_id = {c["id"]: c for c in all_}
        all_ = [by_id[i] for i in cs["only"] if i in by_id]
    if cs.get("allowNotReady"):
        all_ = [{k: v for k, v in c.items() if k not in ("ready", "whyNot")} for c in all_]
    return all_


def is_visible(cs: dict, values: dict) -> bool:
    return all(str(values.get(k, "")) in ids for k, ids in (cs.get("visibleWhen") or {}).items())


def visible_slots(card: dict, values: dict) -> list[dict]:
    return [cs for cs in card["slots"] if is_visible(cs, values)]


def _empty(v: Any) -> bool:
    return v is None or v == ""


def with_defaults(card: dict, args: dict) -> dict:
    """보이는 칸 중 빈 칸을 카드 기본값으로 채운다. 기본값이 다른 칸을 보이게 할 수 있어 바뀌지 않을 때까지 되풀이한다."""
    out = dict(args)
    for _ in range(len(card["slots"]) + 1):
        changed = False
        for cs in visible_slots(card, out):
            if _empty(out.get(cs["slot"])) and "default" in cs and cs["default"] != "":
                out[cs["slot"]] = cs["default"]
                changed = True
        if not changed:
            break
    return out


# ── 별칭(예전 카드 id) ────────────────────────────────────────
def apply_alias(cat: Catalog, card_id: str, args: dict) -> tuple[str, dict]:
    a = cat.aliases.get(card_id)
    if a is None:
        return card_id, dict(args)
    out = {a.get("rename", {}).get(k, k): v for k, v in args.items() if k not in set(a.get("drop", []))}
    out.update(a.get("args", {}))
    return a["card"], out


# ── 검사 ─────────────────────────────────────────────────────
def check(cat: Catalog, card: dict, args: dict) -> list[str]:
    """문제가 있으면 사람이 읽는 문장 목록(비면 실행할 수 있다). 화면 plan.ts의 validate와 같은 규칙이다."""
    problems: list[str] = []
    vis = visible_slots(card, args)
    known = {cs["slot"] for cs in vis} | SYSTEM_ARGS
    unknown = sorted(k for k in args if k not in known and not _empty(args[k]))
    if unknown:
        problems.append(f"이 카드가 받지 않는 칸입니다: {', '.join(unknown)}")
    for cs in vis:
        d = slot_def(cat, cs)
        v = args.get(cs["slot"])
        if _empty(v):
            if cs.get("required"):
                problems.append(f"{d['label']}을(를) {'선택' if d['type'] in ('enum', 'time30') else '입력'}해 주십시오.")
            continue
        t = d["type"]
        if t in ("enum", "time30"):
            c = next((x for x in choices_of(cat, cs) if x["id"] == str(v)), None)
            if c is None:
                problems.append(f"{d['label']}의 값이 올바르지 않습니다.")
            elif c.get("ready") is False:
                problems.append(f"{d['label']}: {c['label']}은(는) {c.get('whyNot') or '아직 쓸 수 없습니다'}.")
        elif t == "number":
            try:
                n = float(v)
            except (TypeError, ValueError):
                n = float("nan")
            lo, hi = d.get("min"), d.get("max")
            if n != n or (lo is not None and n < lo) or (hi is not None and n > hi):  # n != n: NaN
                rng = f"{lo}~{hi} 사이" if lo is not None and hi is not None else (f"{lo} 이상" if lo is not None else "숫자")
                problems.append(f"{d['label']}은(는) {rng}의 숫자여야 합니다.")
        elif t == "date" and not _DATE.match(str(v)):
            problems.append(f"{d['label']}은(는) YYYY-MM-DD 형식이어야 합니다.")
        elif t == "datetime" and not _DATETIME.match(str(v)):
            problems.append(f"{d['label']}은(는) 날짜와 시각이어야 합니다.")
    for rule in card.get("rules", []):
        if all(str(args.get(k, "")) in ids for k, ids in rule["if"].items()):
            if any(str(args.get(k, "")) not in ids for k, ids in rule["require"].items()):
                problems.append(rule["message"])
    return problems


# ── 계획 → 도구 호출 ─────────────────────────────────────────
@dataclass
class Prepared:
    card: str
    engine: str  # db | law_fixed | law_search
    tool: str | None
    args: dict = field(default_factory=dict)
    status: str = "ok"  # ok | error | unsupported
    notices: list[str] = field(default_factory=list)


def route(card: dict, args: dict) -> tuple[str | None, dict]:
    """카드의 route: 한 칸의 값에 따라 다른 도구를 부른다. 그 값으로 갈라진 경우 그 칸은 도구에 넘기지 않는다."""
    r = card.get("route")
    tool, out = card.get("tool"), dict(args)
    if r:
        hit = r["to"].get(str(args.get(r["by"], "")))
        if hit is not None:
            out.pop(r["by"], None)
            tool = hit["tool"]
            out.update(hit.get("args", {}))
    return tool, out


def prepare(plan: dict, cat: Catalog | None = None) -> Prepared:
    cat = cat or load()
    raw_args = plan.get("args") or {}
    if not isinstance(raw_args, dict):
        return Prepared(str(plan.get("card") or ""), "db", None, status="error", notices=["계획의 칸 형식이 올바르지 않습니다."])
    card_id, args = apply_alias(cat, str(plan.get("card") or ""), raw_args)
    card = cat.cards.get(card_id)
    if card is None:
        return Prepared(card_id, "db", None, status="error", notices=[f"모르는 카드입니다: {card_id or '-'}", *_stale(cat, plan)])
    if card["readiness"] != "ready" or not card.get("tool"):
        return Prepared(card_id, card["engine"], None, status="unsupported", notices=[f"{card.get('waitFor') or '다른 팀의 결과'}가 오면 실행됩니다."])
    args = with_defaults(card, {k: v for k, v in args.items() if not _empty(v)})
    problems = check(cat, card, args)
    if problems:
        return Prepared(card_id, card["engine"], None, args, "error", [*problems, *_stale(cat, plan)])
    tool, call_args = route(card, {k: v for k, v in args.items() if k in SYSTEM_ARGS or is_visible(_slot(card, k), args)})
    for cs in card["slots"]:  # 숫자 칸은 숫자로
        if cat.slots[cs["slot"]]["type"] == "number" and cs["slot"] in call_args:
            n = float(call_args[cs["slot"]])
            call_args[cs["slot"]] = int(n) if n.is_integer() else n
    return Prepared(card_id, card["engine"], tool, call_args)


def _slot(card: dict, name: str) -> dict:
    return next((cs for cs in card["slots"] if cs["slot"] == name), {"slot": name, "visibleWhen": {"__never__": []}})


def _stale(cat: Catalog, plan: dict) -> list[str]:
    v = plan.get("version")
    return [f"화면의 카드 목록({v})이 서버({cat.version})와 다릅니다. 화면을 새로고침해 주십시오."] if v and v != cat.version else []


def cards_for_tool(tool: str, cat: Catalog | None = None) -> list[tuple[str, dict]]:
    """이 도구를 부르는 (카드 id, 그 경로에서 고정되는 칸) 목록. 문서·시험용."""
    cat = cat or load()
    out = []
    for c in cat.cards.values():
        if c.get("tool") == tool and not c.get("route"):
            out.append((c["id"], {}))
        for val, hit in (c.get("route") or {}).get("to", {}).items():
            if hit["tool"] == tool:
                out.append((c["id"], {c["route"]["by"]: val}))
        if c.get("route") and c.get("tool") == tool and not any(h["tool"] == tool for h in c["route"]["to"].values()):
            out.append((c["id"], {}))
    return out


__all__ = ["CATALOG_PATH", "Catalog", "Prepared", "apply_alias", "cards_for_tool", "check", "choices_of", "load", "prepare", "route", "slot_def", "time30_choices", "visible_slots", "with_defaults"]
