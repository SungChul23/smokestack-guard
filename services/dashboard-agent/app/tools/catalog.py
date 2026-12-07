"""카드 카탈로그(app/catalog/cards.json)를 읽고, 화면이 보낸 카드 계획을 서버에서 다시 검사해 '어느 도구를 어떤 칸으로 부를지'로 바꾼다.

화면(web-v2 agent/cards/plan.ts)이 같은 파일의 복사본으로 같은 검사를 한다. 서버가 다시 하는 이유:
- 화면 검사는 우회할 수 있다(직접 요청, 오래된 화면, 저장된 계획).
- 화면과 서버의 카탈로그가 어긋나면(배포 사이) 조용히 다른 답을 하지 않고 이유를 말해야 한다.

모델은 쓰지 않는다. 결과는 Prepared 하나: 실행할 도구와 칸, 또는 사람이 읽는 문제 목록.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).resolve().parents[1] / "catalog" / "cards.json"
SYSTEM_ARGS = frozenset({"target", "target_b"})  # target_b: 비교 카드의 두 번째 대상을 후보에서 고른 것  # 시스템이 넣는 칸(지도에서 고른 대상, 후보 중 고른 대상의 식별자)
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
    starters: list[dict]  # 채팅 첫 화면 카드 후보(화면이 상황에 맞는 3장을 고른다)
    drawer: dict[str, dict]  # 상세 서랍 카드: 굴뚝 상태(high·missing)별 1장
    next_rules: dict[str, list[dict]]  # 꼬리물기: 카드 id → 규칙 목록(pick_next)
    aliases: dict[str, dict]


def waiting_titles(cat: Catalog) -> list[str]:
    """아직 준비 중인 카드의 제목(다른 팀 결과를 기다림). 프롬프트의 '준비 중' 목록이 이것이다."""
    return [c["title"] for c in cat.cards.values() if c.get("readiness") == "waiting"]


def form_only_cards(cat: Catalog, tool_names: set[str]) -> list[dict]:
    """준비된 DB 카드 가운데 모델 도구로는 부를 수 없는 것(카드 전용). 입력창에서는 request_form으로 그 카드의 폼을 연다."""
    return [c for c in cat.cards.values()
            if c.get("readiness") == "ready" and c.get("engine", "db") == "db" and c["id"] not in tool_names and c.get("tool") not in tool_names]


@lru_cache(maxsize=1)
def load(path: str | None = None) -> Catalog:
    raw = json.loads(Path(path or CATALOG_PATH).read_text(encoding="utf-8"))
    return Catalog(
        version=raw["version"],
        slots=raw["slots"],
        categories=raw["categories"],
        cards={c["id"]: c for c in raw["cards"]},
        starters=raw.get("starters", {}).get("list", []),
        drawer={k: v for k, v in raw.get("drawer", {}).items() if not k.startswith("$")},
        next_rules={k: v for k, v in raw.get("next", {}).items() if not k.startswith("$")},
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
                problems.append(f"{d['label']}{josa(d['label'], '을를')} {'선택' if d['type'] in ('enum', 'time30') else '입력'}해 주십시오.")
            continue
        t = d["type"]
        if t in ("enum", "time30"):
            c = next((x for x in choices_of(cat, cs) if x["id"] == str(v)), None)
            if c is None:
                problems.append(f"'{d['label']}' 값이 올바르지 않습니다.")
            elif c.get("ready") is False:
                problems.append(f"{c['label']}{josa(c['label'], '은는')} 아직 볼 수 없습니다({c.get('whyNot') or '준비 중'}).")
        elif t == "number":
            try:
                n = float(v)
            except (TypeError, ValueError):
                n = float("nan")
            lo, hi = d.get("min"), d.get("max")
            if n != n or (lo is not None and n < lo) or (hi is not None and n > hi):  # n != n: NaN
                rng = f"{lo}~{hi} 사이" if lo is not None and hi is not None else (f"{lo} 이상" if lo is not None else "숫자")
                problems.append(f"{d['label']}{josa(d['label'], '은는')} {rng}의 숫자여야 합니다.")
        elif t == "date" and not _DATE.match(str(v)):
            problems.append(f"{d['label']}{josa(d['label'], '은는')} YYYY-MM-DD 형식이어야 합니다.")
        elif t == "datetime" and not _DATETIME.match(str(v)):
            problems.append(f"{d['label']}{josa(d['label'], '은는')} 날짜와 시각이어야 합니다.")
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
    card_args: dict = field(default_factory=dict)  # 기본값을 채우고 보이는 칸만 남긴 카드 칸(경로로 가르기 전). 계획 키·꼬리물기가 쓴다
    key: str = ""  # 같은 계획이면 같은 값(plan_key)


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


def josa(word: str, pair: str) -> str:
    """받침에 맞는 조사(을를·은는·이가). 마지막 글자가 한글이 아니면(괄호·영문) 앞의 한글로 본다. 12-04 점검: '날짜을(를)'."""
    word = re.sub(r"\s*\([^)]*\)\s*$", "", str(word)) or str(word)  # '먼지(TSP)' → '먼지'
    for ch in reversed(word):
        code = ord(ch) - 0xAC00
        if 0 <= code <= 11171:
            return pair[0] if code % 28 else pair[1]
        if ch.isalnum():
            return pair[0] + "(" + pair[1] + ")"
    return pair[0] + "(" + pair[1] + ")"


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
    kept = {k: v for k, v in args.items() if k in SYSTEM_ARGS or is_visible(_slot(card, k), args)}
    for cs in card["slots"]:  # 숫자 칸은 숫자로
        if cat.slots[cs["slot"]]["type"] == "number" and cs["slot"] in kept:
            n = float(kept[cs["slot"]])
            kept[cs["slot"]] = int(n) if n.is_integer() else n
    tool, call_args = route(card, kept)
    return Prepared(card_id, card["engine"], tool, call_args, card_args=kept, key=plan_key(card_id, kept))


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



# ── 계획 키 ──────────────────────────────────────────────────
def plan_key(card_id: str, card_args: dict) -> str:
    """같은 카드·같은 칸(기본값을 채운 뒤)이면 같은 키. 화면은 서버가 돌려준 키만 모아 보낸다(seen): 화면이 따로 계산하지 않는다."""
    body = json.dumps({"card": card_id, "args": {k: card_args[k] for k in sorted(card_args) if not _empty(card_args[k])}}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]


# ── 꼬리물기 ─────────────────────────────────────────────────
def _path(obj: Any, path: list[str]) -> Any:
    for k in path:
        if isinstance(obj, list):
            obj = obj[int(k)] if k.isdigit() and int(k) < len(obj) else None
        elif isinstance(obj, dict):
            obj = obj.get(k)
        else:
            return None
    return obj


def _holds(op: str, v: Any) -> bool:
    """조건 한 개: gte:N · gt:N · lte:N · lt:N · eq:값 · in:a|b · null · notnull. 숫자 비교는 값이 없으면 거짓."""
    if op == "null":
        return v is None
    if op == "notnull":
        return v is not None
    kind, _, want = op.partition(":")
    if kind in ("gte", "gt", "lte", "lt"):
        try:
            n = float(v)
        except (TypeError, ValueError):
            return False
        w = float(want)
        return {"gte": n >= w, "gt": n > w, "lte": n <= w, "lt": n < w}[kind]
    if kind == "eq":
        return str(v) == want
    if kind == "in":
        return str(v) in want.split("|")
    raise ValueError(f"모르는 조건: {op}")


_PERIOD_WORD = {"latest": "지금", "today": "오늘", "yesterday": "어제", "h24": "24시간", "h72": "3일", "week": "지난 7일", "this_week": "이번 주", "last_week": "지난주", "month": "이번 달", "last_month": "지난달"}


def _period_word(args: dict) -> str:
    """꼬리물기 제목의 {period}: 다음 카드가 볼 기간을 말로(날짜 지정이면 그 날짜)."""
    p = str(args.get("period") or "")
    return str(args.get("date") or "") if p == "date" else _PERIOD_WORD.get(p, "")


def _matches(cond: dict, prep: Prepared, rows: list[dict], summary: dict) -> bool:
    for where, op in cond.items():
        if where == "rows":
            v: Any = len(rows)
        elif where.startswith("arg."):
            v = prep.card_args.get(where[4:])
        elif where.startswith("summary."):
            v = _path(summary, where.split(".")[1:])
        elif where.startswith("rows."):
            v = _path(rows, where.split(".")[1:])
        else:
            raise ValueError(f"모르는 조건 위치: {where}")
        if not _holds(op, v):
            return False
    return True


def pick_next(
    prep: Prepared,
    rows: list[dict],
    summary: dict,
    seen: set[str] | frozenset[str] = frozenset(),
    *,
    row_target: Callable[[dict], str | None] = lambda _r: None,
    same_subject: Callable[[dict], str] = lambda _a: "",
    cat: Catalog | None = None,
) -> dict | None:
    """방금 실행한 카드의 결과로 다음에 볼 카드 1장을 고른다(모델 호출 없음).
    위에서부터 처음 맞는 규칙 하나. 만든 계획이 검사를 못 통과하거나, 이미 본 계획(seen)·방금 계획과 같으면 다음 규칙으로 간다.
    row_target(행) → '사업장id:굴뚝번호'(행에서 대상을 못 찾으면 None), same_subject(카드 칸) → 이번 대상의 이름."""
    cat = cat or load()
    if prep.status != "ok":
        return None
    skip = set(seen) | {prep.key}
    for rule in cat.next_rules.get(prep.card, []):
        if not _matches(rule.get("if", {}), prep, rows, summary):
            continue
        args = {k: prep.card_args[k] for k in rule.get("keep", []) if k in prep.card_args}
        subject = ""
        how = rule.get("target")
        if how in ("row0", "rowWhere", "rowMax"):
            if how == "row0":
                row = rows[0] if rows else None
            elif how == "rowMax":  # 그 칸 값이 가장 큰 행(값이 없는 행은 뺀다). 예: 사업장 굴뚝 중 기준 대비가 가장 높은 굴뚝
                field = rule.get("rowMax", "")
                cands = [r for r in rows if isinstance(r.get(field), (int, float)) and not isinstance(r.get(field), bool)]
                row = max(cands, key=lambda r: r[field]) if cands else None
            else:
                row = next((r for r in rows if all(str(r.get(k)) == str(v) for k, v in rule.get("rowWhere", {}).items())), None)
            target = row_target(row) if row else None
            if not target:
                continue
            args.update({"scope": "stack_selected", "target": target})
            args.pop("name", None)
            # 행의 이름이 '굴뚝 1'처럼 사업장 없이 짧을 수 있어(사업장 굴뚝 목록) 대상으로 다시 이름을 만든다
            subject = same_subject({"target": target}) or str(row.get("subject") or "")
        elif how == "rowFields":  # 첫 행의 칸 값을 다음 카드의 칸으로(예: 가장 심한 굴뚝의 시도 → 지역 범위). 굴뚝을 고르지 않는다
            row = rows[0] if rows else None
            picked = {arg: row.get(field) for arg, field in rule.get("rowArgs", {}).items()} if row else {}
            if not picked or any(v in (None, "") for v in picked.values()):
                continue
            args.update(picked)
        elif how == "same":
            subject = same_subject(prep.card_args)
        args.update(rule.get("args", {}))
        nxt = prepare({"card": rule["card"], "args": args}, cat)
        if nxt.status != "ok" or nxt.key in skip:
            continue
        title = rule["title"].replace("{subject}", subject).replace("{period}", _period_word(nxt.card_args)).replace("{region}", str(nxt.card_args.get("region") or ""))
        title = " ".join(title.split())
        return {"title": title, "reason": rule.get("reason", ""), "plan": {"card": nxt.card, "args": nxt.card_args, "version": cat.version}, "key": nxt.key}
    return None


__all__ = ["CATALOG_PATH", "Catalog", "Prepared", "apply_alias", "cards_for_tool", "check", "choices_of", "load", "pick_next", "plan_key", "prepare", "route", "slot_def", "time30_choices", "visible_slots", "with_defaults"]
