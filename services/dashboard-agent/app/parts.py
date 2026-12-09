"""여러 질문을 번호로 나눠 처리한다(12-09 결정).

- 질문 번호는 코드가 정한다: 호출 순서가 번호이고, 앞 결과를 받아 이어지는 호출(from_step)은 그 앞 호출과 같은 번호다(모델에게 번호를 시키지 않는다).
- 모델이 고르는 칸은 from_step 하나(앞 호출 결과 전체를 다음 호출의 대상으로).
- 실행은 부분마다 따로: 칸이 모자란 부분은 폼으로 묻고(폼 번호 = 질문 번호), 나머지 부분은 그대로 실행한다. 못 한 부분은 왜 못 했는지 말한다.
- 폼에 걸린 단계에 기대는 다음 단계는 pending으로 남겨 두었다가, 폼 값이 오면 LLM 없이 이어 실행한다(continue_parts).
- 답은 질문 번호 순서대로 ①②… 로 낸다.
"""

from __future__ import annotations

from typing import Any

from app.tools.core import ToolResult

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"
META_KEYS = ("part", "from_step")


def num(n: int) -> str:
    return CIRCLED[n - 1] if 1 <= n <= len(CIRCLED) else f"({n})"


def result_ids(res: ToolResult, label: str) -> dict | None:
    """결과의 행에서 다음 단계 대상(사업장 또는 굴뚝 목록). 사업장 칸이 있으면 사업장, 아니면 굴뚝."""
    sites = list(dict.fromkeys(str(r["site_id"]) for r in res.rows if r.get("site_id")))
    stacks = list(dict.fromkeys(str(r["stack_key"]) for r in res.rows if r.get("stack_key")))
    if sites and (not stacks or len(sites) < len(stacks)):
        return {"sites": sites, "label": f"{label} 사업장 {len(sites)}곳"}
    if stacks:
        return {"stacks": stacks, "label": f"{label} 굴뚝 {len(stacks)}곳"}
    return None


class Parts:
    """한 질문 처리 안의 번호별 상태."""

    def __init__(self) -> None:
        self.meta: dict[str, dict[str, int | None]] = {}  # 호출 id → {part, from}
        self.state: dict[int, dict[str, list]] = {}  # part → {results, forms, fails}
        self.step_res: dict[int, ToolResult | None] = {}  # 이번 차례 호출 순번 → 결과(None = 폼으로 물음)
        self.step_part: dict[int, int | None] = {}
        self.pending: list[dict[str, Any]] = []

    def take(self, calls: list[dict]) -> None:
        """호출 칸에서 from_step을 떼고 번호를 매긴다(호출 순서, 이어 받는 호출은 앞 호출과 같은 번호)."""
        first = not self.meta  # 번호는 첫 차례에만(그 뒤 차례는 같은 질문을 이어 고른 것)
        by_step: dict[int, int] = {}
        n = 0
        for i, c in enumerate(calls, 1):
            a = dict(c.get("args") or {})
            a.pop("part", None)
            f = _int(a.pop("from_step", None))
            c["args"] = a
            if not first:
                self.meta[c["id"]] = {"part": None, "from": f}
                continue
            if f and f in by_step:
                part = by_step[f]
            else:
                n += 1
                part = n
            by_step[i] = part
            self.meta[c["id"]] = {"part": part, "from": f}

    def part_of(self, cid: str) -> int | None:
        return (self.meta.get(cid) or {}).get("part")

    def from_of(self, cid: str) -> int | None:
        return (self.meta.get(cid) or {}).get("from")

    def _p(self, part: int | None) -> dict[str, list]:
        return self.state.setdefault(part or 0, {"results": [], "forms": [], "fails": [], "waits": []})

    def ok(self, part: int | None, res: ToolResult) -> None:
        self._p(part)["results"].append(res)

    def ask(self, part: int | None, form: dict) -> None:
        self._p(part)["forms"].append(form)

    def fail(self, part: int | None, reason: str) -> None:
        self._p(part)["fails"].append(reason)

    def wait(self, part: int | None, from_part: int | None) -> None:
        self._p(part)["waits"].append(from_part)

    def active(self) -> bool:
        """번호 답을 쓸까: 질문이 둘 이상이면서 물어본·못 한·기다리는 부분이 있거나, 앞 결과를 이어 받은 호출이 있다. 그 밖은 지금 답 그대로."""
        many = len({m["part"] for m in self.meta.values() if m.get("part")}) >= 2
        stuck = any(p and (s["forms"] or s["fails"] or s["waits"]) for p, s in self.state.items())
        return (many and stuck) or any(m.get("from") for m in self.meta.values())

    def source(self, step: int) -> tuple[str, ToolResult | None]:
        """앞 단계의 상태: ok(결과) · asked(폼으로 물어 아직 없음) · missing."""
        if step not in self.step_res:
            return "missing", None
        res = self.step_res[step]
        return ("asked", None) if res is None else ("ok", res)

    def render(self, render_fn: Any) -> tuple[list[str], list[dict], list[dict]]:
        """→ (답 글 조각들, 번호 폼 목록, 부분 요약). 질문 번호 순서."""
        texts: list[tuple[str, str]] = []
        forms, summary, foots = [], [], []

        from app.tools.render import (
            _footer,  # 기준 시각 줄을 만드는 곳(같은 줄을 다시 정의하지 않는다)
        )

        def strip_foot(r: ToolResult) -> str:  # 기준 시각 줄은 부분마다 두지 않고 끝에 한 번
            t, f = render_fn(r), _footer(r)
            if f and t.endswith("\n" + f):
                foots.append(f)
                return t[: -len(f) - 1]
            return t

        for part in sorted(k for k in self.state if k):
            s = self.state[part]
            head = num(part)
            body = [strip_foot(r) for r in s["results"]]
            if s["forms"]:
                for f in s["forms"]:
                    forms.append({**f, "part": part, "label": head})
                body.append(f"아래 폼 {head}에서 " + _form_need(s["forms"][0]))
            for fp in dict.fromkeys(s["waits"]):
                body.append(f"폼 {num(fp)}을(를) 채우면 이어서 답합니다." if fp else "앞 단계의 폼을 채우면 이어서 답합니다.")
            for why in dict.fromkeys(s["fails"]):
                body.append(f"못 했습니다: {why}")
            status = ("failed" if s["fails"] and not s["results"] else ("asked" if s["forms"] else ("waiting" if s["waits"] and not s["results"] else "ok")))
            summary.append({"part": part, "status": status, "reasons": list(dict.fromkeys(s["fails"]))})
            text = "\n".join(b for b in body if b)
            if texts and texts[-1][1] == text and s["fails"] and not s["results"]:  # 같은 이유로 못 한 부분은 번호만 묶는다(같은 문장을 되풀이하지 않게)
                texts[-1] = (texts[-1][0] + head, text)
            else:
                texts.append((head, text))
        out = [f"{h} {t}" for h, t in texts]
        rest = self.state.get(0)
        if rest and (rest["results"] or rest["fails"]):  # 번호 없는 호출(이어 고른 다음 차례 등)
            out += [strip_foot(r) for r in rest["results"]] + [f"못 했습니다: {w}" for w in dict.fromkeys(rest["fails"])]
        return out + list(dict.fromkeys(foots)), forms, summary


def continue_parts(filled: list[dict], pending: list[dict], *, run_plan: Any, run_tool: Any, render_fn: Any) -> dict[str, Any]:
    """번호 폼을 채운 뒤 이어 실행(LLM 없이). filled: [{part, plan}](폼이 만든 카드 계획), pending: [{part, tool, args, from_part}].
    run_plan(plan) → ToolResult, run_tool(tool, args) → ToolResult. 폼 부분을 실행하고, 그 결과 전체를 대상으로 기다리던 단계를 실행한다."""
    pp = Parts()
    by_part: dict[int, ToolResult] = {}
    for f in sorted(filled, key=lambda x: int(x.get("part") or 0)):
        part = _int(f.get("part"))
        pp.meta[f"form{part}"] = {"part": part, "from": None}
        res = run_plan(f.get("plan") or {})
        by_part[part or 0] = res
        if res.status in ("error", "unsupported"):
            pp.fail(part, " ".join(res.notices) or "처리하지 못했습니다.")
        elif res.status == "needs_input":
            pp.fail(part, "대상을 하나로 정하지 못했습니다. 폼에서 다시 골라 주십시오.")
        else:
            pp.ok(part, res)
    for w in pending:
        part, src = _int(w.get("part")), by_part.get(_int(w.get("from_part")) or 0)
        pp.meta[f"wait{part}"] = {"part": part, "from": 1}
        ids = result_ids(src, "앞 단계") if src is not None and src.status == "ok" else None
        if not ids:
            pp.fail(part, "앞 단계 결과에 이어 쓸 사업장·굴뚝이 없어 이어서 하지 못했습니다.")
            continue
        args = {**{k: v for k, v in (w.get("args") or {}).items() if k not in ("scope", "name", "region", "target")}, "ids": ids}
        res = run_tool(str(w.get("tool")), args)
        (pp.fail(part, " ".join(res.notices) or "처리하지 못했습니다.") if res.status in ("error", "unsupported") else pp.ok(part, res))
    texts, _forms, summary = pp.render(render_fn)
    st = {x["status"] for x in summary}
    return {"status": "refused" if st == {"failed"} else ("partial" if "failed" in st else "ok"), "text": "\n\n".join(texts), "parts": summary,
            "results": [r.to_dict() for s in pp.state.values() for r in s["results"]]}


def _form_need(form: dict) -> str:
    if form.get("pick"):
        return str(form["pick"].get("message") or "대상을 골라 주십시오.")
    miss = form.get("missing") or []
    return f"{', '.join(map(str, miss))}을(를) 채워 주십시오." if miss else "조건을 골라 주십시오."


def _int(v: Any) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None
