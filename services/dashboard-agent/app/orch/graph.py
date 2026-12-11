"""오케스트레이터: chat._ask의 '모델이 도구를 고른다' 한 번을 대신한다(같은 응답 모양을 돌려준다).

한 질문 안에서만 산다. 상태는 RDS 대화 기록이 정본이다(LangGraph 체크포인터는 쓰지 않는다).
step() 첫 호출:  고정 계획 → Supervisor(코드 → 모델 분류 → 일반) → StateGraph의 Send로 분야 Agent를 동시에 부른다.
step() 다음 호출: chat이 돌려준 도구 결과를 그 호출을 낸 Agent에게만 이어 준다.
  - 오류 결과(호출 검사 피드백) → 그 Agent가 다시 고른다(1회, chat의 재시도 규칙).
  - 정상 결과인데 중간 도구(find)를 낸 Agent → 결과를 보고 한 번 더 고른다(research 11 R1, chat이 1회만 허용).
Agent가 pass를 고르면(첫 차례만) pass.to가 가리킨 아직 안 부른 분야 Agent로 한 번만 다시 보낸다(12-06: 분류가 틀려도 복구).
다시 보낸 Agent도 넘기거나 가리킨 분야가 없으면 모델을 더 부르지 않고 '이해하지 못함' 고정 문장.
"""

from __future__ import annotations

import operator
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Annotated, Any, TypedDict

from app.orch.prompts import AGENTS, DATA_TOOLS, INTERMEDIATE, JUDGE_ALIASES, R_SUP, ROUTE, SPECS
from app.orch.route import code_route, fixed_plan
from app.tools import semantic
from app.tools.llm_schema import tool_schema

MAX_AGENTS = 3


def _allowed(tools: list[dict]) -> set[str]:
    """Agent가 부를 수 있는 도구 이름: 디스패처 q는 tool 허용 값, 나머지는 도구 이름."""
    out: set[str] = set()
    for t in tools:
        s = t["toolSpec"]
        if s["name"] == "q":
            out |= set(s["inputSchema"]["json"]["properties"]["tool"].get("enum") or [])
        else:
            out.add(s["name"])
    return out


_DATA_INNER = set(semantic.TARGETS) | set(DATA_TOOLS)  # data·why·info가 풀려 가는 내부 도구 + 옛 q 이름(기록·시험이 쓰는 이름, 12-09)
ALLOWED = {a: _allowed(tools) | (set(JUDGE_ALIASES) if a in ("decision", "general") else set()) | (_DATA_INNER if a in ("data", "general") else set())
           for a, (_, tools) in AGENTS.items()}  # 옛 판정 이름도 받는다
_UNCLEAR = {"toolUse": {"toolUseId": "pass-all", "name": "cannot", "input": {"why": "unclear"}}}  # 맡을 Agent가 없을 때의 고정 안내


class _GState(TypedDict, total=False):
    domains: list[str]
    outputs: Annotated[list, operator.add]


def normalize(call: dict, now: datetime) -> dict:
    """서버가 채우는 것(모델에게 안 보임): 빠진 scope, date만 있으면 period=date(그 도구에 date 칸이 있을 때만), 폼 missing.
    research 11 R3: date 칸이 없는 도구에 어제·오늘 날짜가 오면 yesterday·today로 바꾸고, 그 밖의 날짜는 버린다."""
    t, a = call["tool"], dict(call["args"])
    if t == "request_form":
        a.setdefault("missing", [])
        return {**call, "args": a}
    if t == "first_seen":  # 이름 별칭(12-05): '자료가 언제부터'를 숨은 칸(view=first) 대신 이름으로 고르게 한다
        t, a = "last_ok", {**a, "view": "first"}
        call = {**call, "tool": t}
    sch = (SPECS.get(t) or tool_schema(t) or {}).get("properties", {})  # 카드 전용 도구도(2026-12-05)
    if not sch:
        return {**call, "args": a}
    if "name" in sch and "query" not in sch and not a.get("name") and a.get("query"):  # 이름을 찾기 칸(query)에 넣은 것: 같은 뜻이니 이름 칸으로(12-06 측정: 버려져 이름 없는 사업장 보기)
        a["name"] = a.pop("query")
    if "scope" in sch and not a.get("scope"):
        allowed = sch["scope"].get("enum") or []
        if a.get("name"):
            a["scope"] = "stack_named" if "stack_named" in allowed and re.search(r"\d|굴뚝", str(a["name"])) else ("site_named" if "site_named" in allowed else (allowed or [None])[0])
        elif a.get("region") and "region" in allowed:
            a["scope"] = "region"
        elif "national" in allowed:
            a["scope"] = "national"
    days = a.pop("days", None)
    if isinstance(days, int) and not isinstance(days, bool) and days > 0 and not a.get("date_from"):  # '최근 N일'(12-05): 정해진 기간 값으로 옮기지 않고 날짜 범위로
        if "date_from" in sch:
            a["date_from"], a["date_to"] = (now.date() - timedelta(days=min(days, 92) - 1)).isoformat(), now.date().isoformat()
            a.pop("period", None)
        elif "period" in sch:  # 날짜 범위를 받지 않는 도구는 그 날수를 덮는 가장 짧은 기간(답 제목에 실제 기간이 보인다)
            a["period"] = "today" if days <= 1 else ("h72" if days <= 3 else ("week" if days <= 7 else "month"))
    if a.get("date") and not a.get("period") and "period" in sch:
        if "date" in sch:
            a["period"] = "date"
        else:
            d = str(a["date"])[:10]
            rel = {now.date().isoformat(): "today", (now.date() - timedelta(days=1)).isoformat(): "yesterday"}.get(d)
            if rel:
                a["period"] = rel
    keep = ({"detail"} if t == "cannot" else set()) | {"part", "from_step"}  # 코드가 넣는 칸(12-09: 못 하는 이유) + 질문 번호·앞 단계
    return {**call, "args": {k: v for k, v in a.items() if k in sch or k in keep}}


class Orchestrator:
    def __init__(self, *, bedrock: Any, model_id: str, question: str, prev_domain: str | None, now: datetime, led: Any, tr: Any, converse: Any, recent: str = "",
                 name_plan: list[dict] | None = None, has_history: bool = False) -> None:
        self.bedrock, self.model_id, self.q, self.prev, self.now = bedrock, model_id, question, prev_domain, now
        self.name_plan = name_plan  # 입력이 이름뿐일 때의 고정 계획(route.name_only_plan, DB가 필요해 chat이 만든다)
        self.has_history = has_history  # 직전 답이 있나(기준을 묻는 말에 모델 없이 답한다)
        self.recent = recent  # Supervisor에게 주는 직전 맥락 한 줄('[직전] 데이터 · 초과 이력 · ㈜고려제지 굴뚝 4'): '이렇게·그거'를 알아보게(12-04 실측)
        self.led, self.tr, self.converse = led, tr, converse
        self.native: dict[str, list] = {}  # Agent마다 자기 도구 이름(q)으로 된 대화
        self.owner: dict[str, str] = {}  # toolUseId → Agent
        self.tool_of: dict[str, str] = {}  # toolUseId → 풀어 낸 도구 이름
        self.text_only: list[str] = []  # 지난 차례에 글만 낸 Agent(글 피드백을 받을 쪽)
        self.domains: list[str] = []
        self.by = ""
        self.passed = False
        self.ignored: dict[str, list[str]] = {}
        self.part_cannot: list[str] = []  # 조회와 함께 낸 cannot의 이유(따로인 부분의 사과, 12-06)
        self.part_errors: list[str] = []  # 다른 Agent는 답했는데 실패한 Agent(따로인 부분의 사과, 12-06)
        self.part_dropped: list[str] = []  # 자기 분야 밖 도구라 뺀 호출('data:decision_status')
        self.wants_basis = False  # 어떤 Agent가 last_basis를 불렀다(직전 답의 기준 문장을 붙인다)  # Agent별로 버린 toolUseId(cannot): 다음 차례 결과에 짝을 채운다
        self.quiet_passes: list[str] = []  # 여러 Agent 중 '내 몫 없음'으로 넘긴 Agent(일반 Agent는 아무도 답하지 않을 때만)
        self.pass_to: list[str] = []  # 넘긴 Agent가 가리킨 분야(pass.to), 부른 순서대로
        self.tried: list[str] = []  # 이번 질문에 부른 분야 Agent
        self.rerouted = ""  # 다시 보낸 기록('data→law'). 한 질문에 한 번만
        self.user_msg: dict = {}
        self.steps = 0
        self._lock = threading.Lock()

    # ── 기록 ─────────────────────────────────────────────
    def _log(self, stage: str, resp: dict | None, calls: list[dict], text: str, ms: int, error: str = "") -> None:
        from app.chat import _args_for_log, _cut
        from app.guard import mask_pii

        u = (resp or {}).get("usage", {})
        with self._lock:
            n = len(self.led.calls) + 1
            self.led.calls.append({"n": n, "purpose": "tool_choice", "stage": stage, **({"error": error} if error else {}),
                                   "tools": [{"tool": c["tool"], "args": _args_for_log(c["args"])} for c in calls], "text": _cut(mask_pii(text), 300)})
            self.led.tokens_in += int(u.get("inputTokens", 0))
            self.led.tokens_cache += int(u.get("cacheReadInputTokens", 0))
            self.led.tokens_out += int(u.get("outputTokens", 0))
            shown = "; ".join(f"{c['tool']}({', '.join(f'{k}={v}' for k, v in c['args'].items())})" for c in calls) or (f"실패({error})" if error else "도구 없이 글 답")
            label = "Supervisor" if stage == "route" else f"{stage} Agent"
            self.tr.add("bedrock", label, f"{shown} · {ms}ms · 입력 {u.get('inputTokens', '?')}토큰(캐시 {u.get('cacheReadInputTokens', 0)})")

    # ── Agent 한 번 ──────────────────────────────────────
    def _call_agent(self, agent: str, free: bool = False) -> tuple[list[dict], list[dict], str, str | None]:
        """(밖으로 낼 toolUse 조각, 풀어 낸 호출, 글, pass면 가리킨 분야(없으면 '') 아니면 None).
        분야 Agent는 도구나 pass 중 하나를 꼭 고른다(toolChoice any: 12-04 실측에서 법령 Agent가 글로만 답함). 일반 Agent와 find 뒤 한 번 더(free)는 글 답도 된다."""
        rules, tools = AGENTS[agent]
        t1 = time.perf_counter()
        try:
            resp = self.converse(self.bedrock, self.model_id, rules, list(self.native[agent]), tools, must_use_tool=not free)  # 일반 Agent도 도구·cannot만(12-04 운영: 글 답에 검사 피드백이 샘)
        except Exception as e:
            self._log(agent, None, [], "", int((time.perf_counter() - t1) * 1000), f"{type(e).__name__}: {str(e)[:160]}")
            raise
        parts = resp["output"]["message"]["content"]
        with self._lock:
            self.native[agent].append({"role": "assistant", "content": parts})
        out_parts, calls, passed = [], [], None
        def _name(tu: dict) -> str:
            return str((tu.get("input") or {}).get("tool") or "") if tu["name"] == "q" else tu["name"]

        real = sum(1 for p in parts if "toolUse" in p and _name(p["toolUse"]) not in ("pass", "cannot", "last_basis") and _name(p["toolUse"]) in ALLOWED.get(agent, set()))
        for p in parts:
            if "toolUse" not in p:
                continue
            tu = p["toolUse"]
            name, inp = tu["name"], dict(tu.get("input") or {})
            if name == "pass":
                if real:  # 실제 조회와 함께 낸 pass는 '나머지는 다른 분야'라는 뜻: 조회를 살린다(12-06 측정: 조회까지 버려 데이터 답이 빠짐)
                    with self._lock:
                        self.ignored.setdefault(agent, []).append(tu["toolUseId"])
                else:
                    passed = str(inp.get("to") or "")
                continue
            if name == "last_basis":
                with self._lock:
                    self.wants_basis = True
            if name in ("cannot", "last_basis") and real:  # 실제 조회와 함께 낸 cannot: 호출은 빼고 이유는 남긴다(그 부분만 짧게 사과, 12-06)
                with self._lock:
                    self.ignored.setdefault(agent, []).append(tu["toolUseId"])
                    if name == "cannot":
                        self.part_cannot.append(str(inp.get("why") or "unclear"))
                if name == "cannot":  # 12-09: 번호 답이 이 부분을 '못 했습니다: 이유'로 말하게 chat에도 넘긴다(chat은 cannot을 실행하지 않는다, 짝은 ignored가 채운다)
                    out_parts.append({"toolUse": {"toolUseId": tu["toolUseId"], "name": "cannot", "input": normalize({"tool": "cannot", "args": inp}, self.now)["args"]}})
                continue
            if name == "q":
                name = str(inp.pop("tool", "") or "")
                inp = {k: v for k, v in inp.items() if v not in (None, "", {}, [])}
            meta = {k: inp.pop(k) for k in ("part", "from_step") if k in inp}  # 질문 번호·앞 단계(12-09): 도구 칸이 아니라 실행 순서용
            if name in semantic.RESOLVE:  # 측정 자료 칸 → 내부 조회(12-09, app/tools/semantic.py 한 곳)
                asked = name
                try:
                    name, inp = semantic.resolve(name, {k: v for k, v in inp.items() if v not in (None, "", {}, [])})
                except semantic.Unsupported as e:  # 못 하는 조합: 다른 도구로 바꾸지 않고 이유를 그대로(사용자에게 보인다)
                    self.tr.add("code", "조회 칸", f"{asked} 칸 조합을 조회하지 못함: {e}")
                    name, inp = "cannot", {"why": "unsupported", "detail": str(e)}
                else:
                    self.tr.add("code", "조회 칸", f"{asked} → {name}")
            inp = {**inp, **meta}
            if name not in ALLOWED.get(agent, {name}):  # 자기 분야 밖 도구(이름 목록이 강제되지 않아 통과하던 것, 12-06): 빼고 '일부 처리 못 함'
                with self._lock:
                    self.ignored.setdefault(agent, []).append(tu["toolUseId"])
                    self.part_dropped.append(f"{agent}:{name}")
                self.tr.add("code", "분야 밖 호출", f"{agent} Agent가 자기 도구가 아닌 {name}을 골라 뺌")
                continue
            if name == "ai_judgment":  # 같은 판정 표(12-06): 이름 하나면 판정 상태, 범위면 곧 넘을 곳 목록
                many = not inp.get("name") or inp.get("scope") in ("national", "region", "sites_named", "favorites")
                name = "forecast" if many else "decision_status"
                inp = {k: v for k, v in inp.items() if k != ("view" if many else "top_n")}
            c = normalize({"tool": name, "args": inp}, self.now)
            calls.append(c)
            with self._lock:
                self.owner[tu["toolUseId"]] = agent
                self.tool_of[tu["toolUseId"]] = c["tool"]
            out_parts.append({"toolUse": {"toolUseId": tu["toolUseId"], "name": c["tool"], "input": c["args"]}})
        text = " ".join(p["text"] for p in parts if "text" in p).strip()
        self._log(agent, resp, calls, text, int((time.perf_counter() - t1) * 1000))
        return out_parts, calls, text, passed

    def _run(self, agent: str, free: bool = False, to_general: bool = True) -> tuple[list[dict], str, str]:
        """Agent 하나(넘기기면 일반 Agent 1회). (조각, 글, 실패 이유).
        to_general=False(여러 Agent 동시): 넘기기는 '내 몫 없음'일 뿐이다. 다른 Agent가 답하면 일반 Agent를 부르지 않는다(12-04 점검)."""
        try:
            parts, calls, text, passed = self._call_agent(agent, free)
        except Exception as e:  # noqa: BLE001 한 Agent 실패: 나머지 결과로 답한다(FR-013)
            return [], "", type(e).__name__
        if passed is not None and not to_general:
            with self._lock:
                self.quiet_passes.append(agent)
                self.pass_to.append(passed)
            return [], "", ""
        if passed is not None:
            nxt = self._next_domain([passed])
            if nxt:
                return self._reroute(agent, nxt)
            with self._lock:  # 맡을 곳이 없다: 일반 Agent를 더 부르지 않고 '이해하지 못함' 고정 문장(12-06: 도구 없음은 Bedrock 없이 단답)
                self.passed = True
            self.tr.add("code", "넘기기", f"{agent} Agent가 내 분야가 아니라고 함 → 맡을 분야 없음, 모델 다시 안 부르고 안내")
            return [_UNCLEAR], "", ""
        if not parts and text:
            with self._lock:
                self.text_only.append(agent)
        return parts, text, ""

    def _next_domain(self, wanted: list[str]) -> str:
        """넘긴 Agent가 가리킨 분야 중 다시 보낼 곳. 첫 차례에, 한 질문에 한 번만, 아직 안 부른 분야만."""
        if self.steps != 1 or self.rerouted:
            return ""
        return next((d for d in wanted if d in ("data", "decision", "law") and d not in self.tried), "")

    def _reroute(self, frm: str, to: str) -> tuple[list[dict], str, str]:
        with self._lock:
            self.rerouted = f"{frm}→{to}"
            self.tried.append(to)
            self.domains = [d for d in self.domains if d != frm] + [to]
        self.native[to] = [self.user_msg]
        self.tr.add("code", "다시 보내기", f"{frm} Agent가 내 분야가 아니라며 {to}를 가리킴 → {to} Agent에게 한 번만 다시 보냄")
        return self._run(to)

    # ── 첫 차례: 분야 정하기 → 동시에 부르기 ─────────────────
    def _route(self) -> list[str]:
        from app.orch import open_mode, split_mode

        if open_mode():  # 진단: 분야를 나누지 않고 도구 전체
            self.by = "open"
            self.tr.add("code", "Supervisor", "general (제약 푼 진단 모드)")
            return ["general"]
        if not split_mode():  # 하나짜리(기본, 12-06): Supervisor 없이 Agent 하나(법령 포함). 영상 말만 코드가 따로
            domains, by = code_route(self.q, self.prev)
            if domains == ["video"]:
                self.by = by
                self.tr.add("code", "Supervisor", "video (영상 말)")
                return ["video"]
            self.by = "single"
            self.tr.add("code", "Supervisor", "하나짜리 Agent(분야를 나누지 않음)")
            return ["general"]
        domains, by = code_route(self.q, self.prev)
        if not domains:
            t1 = time.perf_counter()
            try:
                text = (self.recent + "\n" if self.recent else "") + self.q
                resp = self.converse(self.bedrock, self.model_id, R_SUP, [{"role": "user", "content": [{"text": text}]}], [ROUTE], must_use_tool=True)
                got = next((p["toolUse"]["input"].get("d") for p in resp["output"]["message"]["content"] if "toolUse" in p), None) or []
                domains = [d for d in got if d in ("data", "decision", "law")][:MAX_AGENTS]  # 영상은 코드 분류(영상 말)로만(12-04 운영: '1~10까지의 굴뚝'이 영상으로)
                if not domains and got == ["out"]:  # 분명히 무관함만(다른 분야와 함께면 무시): 모델을 더 부르지 않고 고정 문장(12-04 실측 10문장 중 진짜 질문 0개)
                    domains = ["out"]
                by = "model" if domains else "fallback"
                self._log("route", resp, [{"tool": "route", "args": {"d": got}}], "", int((time.perf_counter() - t1) * 1000))
            except Exception as e:  # 분류 호출 실패(예외): 모델을 더 부르지 않고 안내로 끝낸다(12-06: 예외는 Bedrock 없이 단답)
                self._log("route", None, [], "", int((time.perf_counter() - t1) * 1000), f"{type(e).__name__}: {str(e)[:160]}")
                raise
        self.by = by
        if not domains:
            domains = ["general"]
        self.tr.add("code" if by in ("code", "follow") else ("bedrock" if by == "model" else "code"), "Supervisor",
                    f"{'+'.join(domains)} ({ {'code': '분야 말', 'follow': '이어지는 질문', 'model': '모델 분류', 'fallback': '안전망'}.get(by, by) })")
        return domains

    def _first(self, user_msg: dict) -> tuple[list[dict], str, list[str]]:
        from app.orch import open_mode

        whole = None if open_mode() else fixed_plan(self.q)
        plan = whole or (None if open_mode() else self.name_plan)
        if plan:
            self.by, self.domains = "fixed", ["fixed"]
            what = ({"report": "운영 요약 보고", "why_now": "왜 지금 그 상태인가 → 판단 근거"}.get(plan[0]["tool"], "막연한 전체 상태 → 전국 초과·근접·미수신")
                    if whole else f"이름만 입력 → {plan[0]['tool']}")
            self.tr.add("code", "고정 계획", f"{what}(모델 호출 없음)")
            parts = [{"toolUse": {"toolUseId": f"fixed{i}", "name": c["tool"], "input": c["args"]}} for i, c in enumerate(plan)]
            return parts, "", []
        self.domains = self._route()
        if self.domains == ["out"]:
            return [{"toolUse": {"toolUseId": "out0", "name": "cannot", "input": {"why": "out_of_scope"}}}], "", []
        if self.domains == ["video"]:
            return [{"toolUse": {"toolUseId": "video0", "name": "cannot", "input": {"why": "video"}}}], "", []  # 문장은 chat.CANNOT_TEXT(코드)
        agents = [d for d in self.domains if d != "video"]
        self.user_msg, self.tried = user_msg, list(agents)
        for a in agents:
            self.native[a] = [user_msg]
        if len(agents) == 1:
            p, t, e = self._run(agents[0])
            return p, t, [e] if e else []
        return self._parallel(agents)

    def _parallel(self, agents: list[str]) -> tuple[list[dict], str, list[str]]:
        """LangGraph StateGraph + Send: 분야 Agent를 동시에 부르고 결과를 모은다."""
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import Send

        def agent_node(s: dict) -> dict:
            return {"outputs": [(s["agent"], *self._run(s["agent"], to_general=False))]}

        g = StateGraph(_GState)
        g.add_node("agent", agent_node)
        g.add_conditional_edges(START, lambda s: [Send("agent", {"agent": a}) for a in s["domains"]], ["agent"])
        g.add_edge("agent", END)
        res = g.compile().invoke({"domains": agents, "outputs": []})
        order = {a: i for i, a in enumerate(agents)}
        outs = sorted(res.get("outputs") or [], key=lambda o: order.get(o[0], 99))
        parts = [p for o in outs for p in o[1]]
        if any(p["toolUse"]["name"] != "request_form" for p in parts):  # 한 Agent가 실제로 조회하면 다른 Agent의 폼은 띄우지 않는다(12-04 운영: 답 위에 폼)
            dropped = [p for p in parts if p["toolUse"]["name"] == "request_form"]
            if dropped:
                parts = [p for p in parts if p["toolUse"]["name"] != "request_form"]
                self.tr.add("code", "폼 생략", "다른 Agent가 조회해서 폼은 띄우지 않음")
        text = " ".join(o[2] for o in outs if o[2])
        errs = [o[3] for o in outs if o[3]]
        if self.quiet_passes:
            if parts or text:
                self.tr.add("code", "넘기기", f"{'·'.join(self.quiet_passes)} Agent는 내 몫이 없다고 함 → 다른 Agent 답으로 충분해 일반 Agent는 부르지 않음")
            elif not self.passed:  # 모두 넘김: 가리킨 다른 분야가 있으면 한 번만 다시, 없으면 모델을 더 부르지 않고 안내(12-06)
                nxt = self._next_domain(self.pass_to)
                if nxt:
                    p, t, e = self._reroute("·".join(self.quiet_passes), nxt)
                    return p, t, errs + ([e] if e else [])
                self.passed = True
                self.tr.add("code", "넘기기", "모든 Agent가 내 분야가 아니라고 함 → 모델 다시 안 부르고 안내")
                return [_UNCLEAR], "", errs
        return parts, text, errs

    # ── 다음 차례: 결과를 낸 Agent에게만 이어 준다 ─────────────
    def _next(self, user_msg: dict) -> tuple[list[dict], str, list[str]]:
        content = user_msg.get("content") or []
        results = [c["toolResult"] for c in content if "toolResult" in c]
        errors = any(r.get("status") == "error" for r in results)
        by_agent: dict[str, list] = {}
        for r in results:
            a = self.owner.get(r["toolUseId"])
            if a:
                by_agent.setdefault(a, []).append({"toolResult": r})
        texts = [c for c in content if "text" in c]
        if texts and not results:  # 글만 낸 Agent에게 글 피드백
            for a in self.text_only or list(self.native):
                by_agent.setdefault(a, []).extend(texts)
        free = not errors and bool(results)  # 결과를 보고 고르는 차례는 '더 할 것 없음'(글)도 된다
        if not errors:  # 결과를 받은 차례: 중간 도구(find)를 낸 Agent만 한 번 더(R1). 중간 도구가 없으면(결과가 비거나 실패해 chat이 다시 부름) 낸 Agent 모두
            mids = {self.owner.get(r["toolUseId"]) for r in results if self.tool_of.get(r["toolUseId"]) in INTERMEDIATE}
            if mids:
                by_agent = {a: v for a, v in by_agent.items() if a in mids}
        self.text_only = []
        parts_all, text_all, errs = [], [], []
        for a, msg in by_agent.items():
            extra = [{"toolResult": {"toolUseId": i, "content": [{"text": "무시함(조회와 함께 낸 cannot)"}]}} for i in self.ignored.pop(a, [])]
            self.native[a].append({"role": "user", "content": extra + msg})
            p, t, e = self._run(a, free)
            parts_all += p
            if t:
                text_all.append(t)
            if e:
                errs.append(e)
        return parts_all, " ".join(text_all), errs

    def step(self, messages: list[dict]) -> dict:
        """chat._ask가 _converse 대신 부른다. 같은 모양의 응답({'output':{'message':{'content':[...]}}})을 돌려준다."""
        self.steps += 1
        parts, text, errs = (self._first if self.steps == 1 else self._next)(messages[-1])
        if errs and not parts and not text:
            raise RuntimeError("Agent 호출 실패: " + ",".join(errs))
        if errs:  # 다른 Agent는 답했다: 실패한 부분만 짧게 사과(12-06)
            self.part_errors += errs
        content = ([{"text": text}] if text else []) + parts
        return {"output": {"message": {"role": "assistant", "content": content}}, "usage": {}}

    def wants_follow(self, calls: list[dict]) -> bool:
        """방금 실행한 호출 중 중간 도구(find)가 있으면 그 결과를 보고 한 번 더 고르게 한다."""
        return any(c.get("tool") in INTERMEDIATE for c in calls)

    def evidence(self) -> dict:
        return {"domains": self.domains, "by": self.by, "passed": self.passed, "steps": self.steps, **({"rerouted": self.rerouted} if self.rerouted else {})}

