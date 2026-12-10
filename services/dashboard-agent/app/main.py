"""에이전트 서버 최소 앱 (배포 길 확인용). D·E가 LangChain/LangGraph + Bedrock으로 이어서 개발한다.

계약: specs/a-platform/009-service-infra/contracts/app-runtime.md
- 포트 8000, 상태 확인 GET /health
- 모든 에이전트 경로는 /agent/ 아래 (ALB가 접두사를 떼지 않는다)
- 모델은 서버 안에서 돌리지 않고 Bedrock을 API로 호출한다 (서버 메모리 2GB)
- 공개: 운영 확인용(/health, /agent/health)
- 그 밖: 새 라우트는 인자에 `user: CurrentUser`를 붙인다 (app/auth.py)
  = 로그인 + 초대 코드를 통과한 회원(members)
  계약: specs/a-platform/013-google-login-invite/contracts/auth-api.md
"""

import os
import time
import uuid
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import logging_mw
from app.auth import CurrentUser
from app.db import DbUnavailable, get_conn

app = FastAPI(title="tms dashboard agent")
logging_mw.install(app)  # 요청마다 JSON 한 줄 (014). 질문은 log_activity("agent_question", sub)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("APP_ORIGIN", "http://localhost:5173")],
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/health")
def health() -> dict:
    """ALB 상태 확인. LLM·DB를 부르지 않는다."""
    return {"status": "ok"}


@app.get("/agent/health")
def agent_health() -> dict:
    return {"status": "ok", "app": "agent", "version": os.environ.get("APP_VERSION", "local")}


@app.get("/agent/me")
def me(user: CurrentUser) -> dict:
    """로그인 확인용."""
    return {"sub": user.get("sub"), "username": user.get("username")}


# ── 카드 요청 실행 ────────────────────────────────────────────
# 화면의 카드 폼이 만든 요청 계획(plan.card + plan.args + plan.version)을 받아 서버에서 다시 검사하고 도구를 부른다.
# DB 카드와 규정 바로 보기는 모델을 쓰지 않는다. 배출허용기준·위반처분·조문·용어 카드만 문서 검색 뒤 모델이 요약한다.
# 사용자 말은 SQL에 바인딩 인자로만 들어간다(app/tools/queries.py).
class CardRequest(BaseModel):
    plan: dict
    seen: list[str] = []  # 이번 대화에서 이미 실행한 계획 키(응답의 plan_key). 꼬리물기가 같은 카드를 다시 권하지 않게 한다
    source: str | None = None  # 어디서 눌렀나: starter | next | drawer | help | model | preset | pick (활동 기록용)
    conversation_id: str | None = None  # 서버 대화 기록(spec 323). 없으면 새로 만든다(운영 로그인에서만)
    summary: str | None = None  # 사용자에게 보인 요청 요약(대화 기록의 질문 칸). 두 후보 중 고른 것이면 고른 후보 이름


class SignalRequest(BaseModel):
    conversation_id: str
    kind: str  # rephrase(다르게 묻기 버튼) | new_chat(새 대화 버튼)


@app.post("/agent/signal")
def agent_signal(req: SignalRequest, user: CurrentUser, conn: Annotated[object, Depends(get_conn)]) -> dict:
    """화면만 아는 반응을 그 대화의 마지막 답에 '검토 후보' 신호로 붙인다(spec 323 계약 6절). 저장이 꺼졌거나 남의 대화면 아무것도 하지 않는다."""
    from app.conversation_store import mark_last_answer, store_enabled

    sub = user.get("sub")
    ok = store_enabled(sub) and mark_last_answer(conn, req.conversation_id, sub, req.kind)
    return {"ok": bool(ok)}


@app.get("/agent/conversations")
def my_conversations(user: CurrentUser, conn: Annotated[object, Depends(get_conn)]) -> dict:
    """내 최근 대화 목록(spec 323 후속). 운영 로그인만, 본인 대화만. 저장이 꺼졌으면(로컬) 빈 목록과 enabled=false."""
    from app.conversation_store import list_conversations, store_enabled

    sub = user.get("sub")
    if not store_enabled(sub):
        return {"enabled": False, "items": []}
    items = list_conversations(conn, sub)
    return {"enabled": True, "items": items or [], **({"error": "읽기 실패"} if items is None else {})}


@app.get("/agent/conversations/{conversation_id}")
def my_conversation(conversation_id: str, user: CurrentUser, conn: Annotated[object, Depends(get_conn)]) -> dict:
    """대화 하나의 말풍선. 본인 대화가 아니거나 없으면 404(있는지 여부도 알려 주지 않는다)."""
    from app.conversation_store import load_messages, store_enabled

    sub = user.get("sub")
    msgs = load_messages(conn, conversation_id, sub) if store_enabled(sub) else None
    if msgs is None:
        raise HTTPException(status_code=404, detail="대화를 찾을 수 없습니다.")
    return {"conversation_id": conversation_id, "messages": msgs}


class ReplayRequest(BaseModel):
    seq: int  # 답 말풍선 번호(불러온 대화의 seq)
    i: int = 0  # 그 답의 몇 번째 결과


@app.post("/agent/conversations/{conversation_id}/replay")
def replay_table(conversation_id: str, req: ReplayRequest, user: CurrentUser, conn: Annotated[object, Depends(get_conn)]) -> dict:
    """불러온 대화의 '표 다시 보기'. 저장해 둔 실행 계획을 서버가 꺼내(본인 대화만) 같은 조건으로 DB를 다시 조회한다.
    모델·문서 검색을 부르지 않고, 대화 기록·꼬리물기도 남기지 않는다. 화면이 보낸 계획은 받지 않는다(번호만 받는다)."""
    from app.conversation_store import replay_plan, store_enabled
    from app.tools.core import PsycopgDb
    from app.tools.plan_call import Ctx, PlanError, run_tool
    from app.tools.render import render, render_details

    sub = user.get("sub")
    plan = replay_plan(conn, conversation_id, sub, req.seq, req.i) if store_enabled(sub) else None
    if plan is None:
        raise HTTPException(status_code=404, detail="다시 볼 표를 찾을 수 없습니다.")
    db = PsycopgDb(conn)
    try:
        result = run_tool(plan["tool"], plan["args"], Ctx(db, plan["now"], _favorites(db, user)))  # 답했던 시각을 '지금'으로: 그때의 표를 재현
    except PlanError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    from app.conversation_store import note_seen_table

    note_seen_table(conn, conversation_id, sub, result, plan["now"])  # 사용자가 다시 연 표: 다음 질문이 '그 표 2위'로 가리킬 수 있다
    note = plan["note"]
    want = plan.get("shown_ids") or []
    got = [r.get("stack_key") or r.get("site_id") for r in (result.rows or [])[: len(want)]]
    if want and got != want:  # 그 뒤 늦게 들어온 자료로 순서가 달라졌다: 기록의 목록과 다를 수 있음을 알린다
        note += " 그 뒤 늦게 들어온 자료로 일부 순서가 답할 때와 다릅니다."
    return {"result": result.to_dict(), "text": render(result), "details": render_details(result), "note": note}


@app.post("/agent/conversations/{conversation_id}/resume")
def resume(conversation_id: str, user: CurrentUser, conn: Annotated[object, Depends(get_conn)]) -> dict:
    """대화 불러오기(결정 A, 2026-12-04): 이 지점부터의 턴만 다음 질문의 맥락으로 쓴다. 옛 턴은 화면에만 보이고, 다시 연 표만 맥락에 들어간다."""
    from app.conversation_store import resume_conversation, store_enabled

    sub = user.get("sub")
    if not (store_enabled(sub) and resume_conversation(conn, conversation_id, sub)):
        raise HTTPException(status_code=404, detail="대화를 찾을 수 없습니다.")
    return {"ok": True}


def _now_kst() -> datetime:
    fixed = os.environ.get("AGENT_FIXED_NOW")  # 로컬 시험: 보관 자료로 확인할 때 '지금'을 고정한다 (YYYY-MM-DDTHH:MM, KST)
    if fixed:
        return datetime.fromisoformat(fixed)
    return datetime.now(ZoneInfo("Asia/Seoul")).replace(tzinfo=None)


def get_docs():
    """문서 검색(지식 기반). 꺼져 있거나 연결이 안 되면 None. 시험에서는 덮어쓴다."""
    from app.docs_search import get_docsearch

    return get_docsearch()


def _favorites(db, user) -> list[str]:  # noqa: ANN001
    return [r["target"] for r in db.query("SELECT target FROM app.user_favorite WHERE user_sub = %s", [user.get("sub")])]


@app.get("/agent/catalog/version")
def catalog_version(user: CurrentUser) -> dict:
    """화면이 가진 카드 목록이 서버와 같은지 확인할 때 쓴다."""
    from app.tools.catalog import load

    return {"version": load().version}


@app.post("/agent/card")
def run_card(req: CardRequest, user: CurrentUser, conn: Annotated[object, Depends(get_conn)], docs: Annotated[object, Depends(get_docs)]) -> dict:
    """카드 계획 실행. 검사·엔진 선택은 app/tools/card_runner.py, 카드 정의는 app/catalog/cards.json.
    에이전트가 낸 폼·후보를 채운 것이고 기다리는 질문이 있으면 처음 질문의 남은 부분까지 모델이 이어 답한다(_go_on, app/form_chain.py)."""
    from app import form_chain
    from app.activity_log import emit
    from app.guardrail import get_guardrail
    from app.tools.card_runner import follow_up
    from app.tools.card_runner import run_card as run
    from app.tools.catalog import load
    from app.tools.core import PsycopgDb
    from app.tools.plan_call import Ctx
    from app.tools.render import render, render_details

    made: list[Ctx] = []

    def ctx() -> Ctx:  # DB 카드일 때만 만든다(꼬리물기도 같은 연결을 쓴다)
        if not made:
            db = PsycopgDb(conn)
            made.append(Ctx(db, _now_kst(), _favorites(db, user)))
        return made[0]

    t0 = time.perf_counter()
    w = _waiting(conn, user, req)
    req = req.model_copy(update={"plan": form_chain.fill_plan(req.plan, w)})
    result, prep = run(req.plan, ctx=ctx, docs=docs, guardrail=get_guardrail)
    nxt = follow_up(result, prep, frozenset(str(s) for s in req.seen[-50:]), made[0].db if made else None)
    emit(
        "agent_card",
        sub=user.get("sub"),
        card=prep.card,
        tool=prep.tool,
        engine=prep.engine,
        status=result.status,
        source=(req.source or "")[:20] or None,
        n_rows=len(result.rows or []),
        next_card=nxt["plan"]["card"] if nxt else None,
        ms=int((time.perf_counter() - t0) * 1000),
    )
    out = {
        "result": result.to_dict(),
        "text": render(result),
        "details": render_details(result) if prep.engine == "db" else [],
        "engine": prep.engine,  # 화면의 'AI 요약' 표시(law_search만 모델을 부른다)
        "catalog_version": load().version,
        "plan_key": prep.key or None,  # 화면이 seen에 모은다
        "next": nxt,  # 꼬리물기 카드 1장: {title, reason, plan, key} 또는 null
    }
    more = _go_on(conn, user, req, result, prep, out, docs, w) if w else None
    _record_card_turn(conn, user, req, prep, out, int((time.perf_counter() - t0) * 1000), more)
    return out


def _waiting(conn, user: dict, req: CardRequest) -> dict | None:  # noqa: ANN001
    """이 카드가 에이전트가 낸 폼·후보를 채운 것이면, 기다리는 처음 질문."""
    from app import form_chain, loop_agent
    from app.conversation_store import last_waiting, store_enabled

    if not loop_agent.enabled():
        return None
    sub = user.get("sub")
    w = (last_waiting(conn, req.conversation_id, sub) if req.conversation_id else None) if store_enabled(sub) else form_chain.take_local(sub)
    return w if w and req.source in form_chain.SOURCES else None


def _go_on(conn, user: dict, req: CardRequest, result, prep, out: dict, docs, w: dict) -> dict | None:  # noqa: ANN001
    """폼 체이닝(12-10): 채운 결과로 처음 질문의 남은 부분을 이어 답해 out의 글·결과를 바꾼다. 돌려주는 것은 대화 기록에 쓸 답 전체.
    모델을 못 부르면 카드 답 그대로다."""
    from app import form_chain, ratelimit, targets
    from app.chat import AskInput, ask
    from app.conversation_store import load_context, open_conversation, store_enabled
    from app.guardrail import get_guardrail
    from app.tools.core import PsycopgDb

    sub = user.get("sub")
    stored = store_enabled(sub)
    unknown = result.status == "error" and req.source == "model" and prep.tool == "now_status"  # 이름을 못 찾았다: 같은 폼을 다시 내고 기다린다
    if unknown:
        out["form"] = {"card": "value", "args": {"period": "latest", **({"pollutant": w["item"]} if w.get("item") else {})}, "missing": ["name"], "message": out["text"]}
    if unknown or result.status == "needs_input":  # 채운 이름이 여러 곳: 고른 뒤에 이어 답한다
        w = {**w, "turns": int(w.get("turns") or 0) + 1}
        if not stored:
            form_chain.keep_local(sub, w, w.get("history"))
        return {"waiting": {k: v for k, v in w.items() if k != "history"}}
    if result.status not in ("ok", "empty"):
        return None
    limited = ratelimit.check(sub, conn, _now_kst(), use_db=stored)
    if limited:
        out["text"] += f"\n\n{limited}"
        return None
    db = PsycopgDb(conn)
    args = dict(prep.args)
    target = str(args.get("target") or "")
    name = (targets.name_of(db, target) if target else None) or str(args.get("name") or args.get("region") or "")[:60]
    history = w.get("history") or []
    if stored:
        opened = open_conversation(conn, sub, req.conversation_id)
        got = load_context(conn, opened[0], opened[1], _now_kst().date()) if opened else None
        history = got[0][: -int(w.get("turns") or 1)] if got else []  # 처음 질문부터의 턴은 빼고 그 앞 대화만(처음 질문은 이번 질문으로 들어간다)
    inp = AskInput(message=w["q"], history=history, sub=sub, username=user.get("username"), prev_target=(target, name) if target and name else None)
    filled = form_chain.Filled(result=result, name=name, said=str(w.get("said") or ""), plan={"tool": prep.tool, "args": args})
    more = ask(inp, db=db, bedrock=_bedrock_now(), now=_now_kst(), favorites=_favorites(db, user), guardrail=get_guardrail(), docs=docs, model_id=_model_id(), filled=filled)
    more["waiting"] = form_chain.waiting(w["q"], more, w)  # 빠진 요소가 또 있으면 다음 폼
    more.pop("answered", None)
    if not stored:
        form_chain.keep_local(sub, more["waiting"], history)
    out.update(text=more["text"], results=more["results"], form=more.get("form"), pick=more.get("pick"), trace=more["trace"], status=more["status"], next=None)
    return more


def _want_of(card: str | None) -> str | None:
    from app.tools.plan_call import TOOLS

    h = TOOLS.get(card or "")  # 카드 전용 도구(비교·측정기 이상 등)도(12-05: 대상이 남지 않아 다음 턴 [직전 대상]이 옛 굴뚝)
    return h.want if h else None


def _bedrock_now():
    """이어 답할 때만 모델 클라이언트를 만든다(카드는 대부분 모델을 안 쓴다). 시험이 get_bedrock을 덮어쓰면 그것을 쓴다."""
    return app.dependency_overrides.get(get_bedrock, get_bedrock)()


def _record_card_turn(conn, user: dict, req: CardRequest, prep, out: dict, ms: int, more: dict | None = None) -> None:  # noqa: ANN001
    """카드로 실행한 턴도 대화 기록에 남긴다(spec 323 FR-003). 저장이 꺼졌거나 실패해도 답은 그대로."""
    from app.conversation_store import (
        open_conversation,
        store_enabled,
        summarize_answer,
        write_turn,
    )

    sub = user.get("sub")
    if not store_enabled(sub):
        return
    opened = open_conversation(conn, sub, req.conversation_id)
    if not opened:
        return
    cid, state, _ = opened
    args = (req.plan or {}).get("args") or {}
    if not isinstance(args, dict):  # 모양이 잘못된 요청(12-04 점검: 500)
        args = {}
    chosen = {"id": args.get("target"), "label": req.summary} if req.source == "pick" else None
    ev = summarize_answer({"result": out["result"], "plan": {"card": prep.tool or prep.card, "args": args}, "next": out.get("next"),
                           "plans": [{"tool": prep.tool, "args": dict(prep.args)}] if prep.engine == "db" else []}, route="card", chosen=chosen)
    usage, rid, route = _card_usage(out["result"]), uuid.uuid4().hex[:12], "card"
    if more and "_ledger" in more:  # 폼 체이닝: 이어 답한 결과 전부와 모델 사용. 호출 상한이 세도록 질의 기록은 ask로
        led = more.pop("_ledger")
        ev = summarize_answer(more, route="card", chosen=chosen)
        usage, rid, route = {"tokens": led["tokens"], "interpretation": led["calls"]}, led["request_id"], "ask"
    elif more:
        ev["waiting"] = more["waiting"]
    write_turn(conn, cid, sub, state, question=(req.summary or prep.card or "")[:500], selected=args.get("target"), source=req.source or "card",
               answer_text=out.get("text") or "", evidence=ev, status=out["result"].get("status") or "ok", want=_want_of(prep.tool or prep.card),
               request_id=rid, route=route, latency_ms={"total": ms}, **usage)
    out["conversation_id"] = cid


def _card_usage(result: dict) -> dict:
    """카드 턴의 Bedrock 사용(질의 기록용). 카드는 모델 없이 돌지만, 법령 카드 중 고정 답이 없는 것은 지식 기반 검색 → 요약 모델 → 근거 가드레일을 탄다.
    자유 입력과 같은 형식(chat.bedrock_usage)으로 남겨, 질의 기록으로 비용·흐름을 볼 때 카드 길이 빠지지 않게 한다."""
    from app.chat import bedrock_usage

    calls, tin, tout = bedrock_usage([result])
    return {"tokens": {"in": tin, "cache_read": 0, "out": tout} if calls else {}, "interpretation": calls}


@app.get("/agent/report/daily")
def report_daily_full(day: str, user: CurrentUser, conn: Annotated[object, Depends(get_conn)]) -> dict:
    """전국 일일 리포트 스냅샷의 전체 굴뚝 행(CSV 전체 내려받기용). 스냅샷이 없으면 404."""
    from datetime import date as _date

    from app.tools.core import PsycopgDb
    from app.tools.report_snapshot import full_rows

    try:
        the_day = _date.fromisoformat(day)
    except ValueError as e:
        raise HTTPException(status_code=422, detail="날짜는 YYYY-MM-DD로 주십시오.") from e
    snap = full_rows(PsycopgDb(conn), the_day)
    if snap is None:
        raise HTTPException(status_code=404, detail="그 날짜의 전국 일일 리포트가 아직 없습니다.")
    from app.tools.core import Period, _slots
    from app.tools.report_pdfdata import csv_columns, csv_guide, csv_rows

    d = snap.to_dict()
    s = snap.summary
    if s.get("csv_rows") is not None and len(s["csv_rows"]) == len(snap.rows):
        rows = s["csv_rows"]
    else:  # 예전 스냅샷(CSV 행이 없음): 굴뚝 행으로 만든다
        period = Period("date", snap.meta.period_label or "", snap.meta.start, snap.meta.end, _slots(snap.meta.start, snap.meta.end))
        rows = csv_rows(snap.rows, period, int(s.get("expected_slots") or s["sections"]["overview"]["expected_slots"]))
    return {"columns": snap.columns, "rows": d["rows"], "as_of": d["meta"]["as_of"], "period_label": snap.meta.period_label,
            "csv_columns": s.get("csv_columns") or csv_columns(False), "csv_rows": rows, "csv_guide": csv_guide(False)}


# ── 자유 입력 ────────────────────────────────────────────────
# 입력 가드 → (가드레일) → 모델이 도구 선택 → 코드 검사 → 도구 실행 → 출력. 흐름은 응답의 trace.steps로 보인다(app/chat.py).
class AskContext(BaseModel):
    # 화면에서 고른 대상: "사업장id:굴뚝번호"(굴뚝) 또는 "사업장id"(사업장만). 질문에 이름이 없을 때의 기본 대상이다(우선순위는 prompt.py 규칙 3).
    selectedTarget: str | None = None
    selectionChanged: bool = False  # 직전 질문 뒤에 화면 선택이 바뀌었나(바뀌었으면 직전 대화보다 새 선택을 본다)


class AskRequest(BaseModel):
    message: str
    context: AskContext = AskContext()
    history: list[dict] = []  # 직전 3턴 글. 서버 대화 기록이 켜진 운영에서는 쓰지 않는다(spec 323)
    conversation_id: str | None = None


_bedrock_client = None


def get_bedrock():
    """Bedrock 호출 클라이언트(서버 안에서 모델을 돌리지 않고 API로 부른다). 시험에서는 덮어쓴다."""
    global _bedrock_client
    if _bedrock_client is None:
        from app.local_bridge import bridge_from_env

        _bedrock_client = bridge_from_env()  # 로컬 개발: 모델 호출을 파일 다리로 대신 답한다(AWS 호출 없음)
    if _bedrock_client is None:
        import boto3
        from botocore.config import Config

        # 도구 고르기 응답은 보통 수 초다. 한 번에 오래 매달리지 않고(15초), 요청 한도 초과는 adaptive로 기다렸다 한 번 더 시도한다.
        # 실패하면 chat이 안내 문장(또는 받은 결과 + 사과)으로 답하고, 질문 전체는 AGENT_TIME_BUDGET 안에서 끝낸다(ALB 대기 한도 120초)
        _bedrock_client = boto3.client("bedrock-runtime", region_name="ap-northeast-2", config=Config(read_timeout=15, connect_timeout=5, retries={"max_attempts": 2, "mode": "adaptive"}))
    return _bedrock_client


class ReportAiRequest(BaseModel):
    """리포트 PDF의 AI 요약 재료: 화면이 이미 받은 리포트 숫자(굴뚝 행·수신률·전날 대비)."""

    target: str | None = None
    period_label: str | None = None
    as_of: str | None = None
    in_progress: bool | None = None  # 진행 중인 기간인가(12-09): 끝난 기간이면 AI 예측을 넣지 않고 요약을 기준 시각과 상관없이 저장해 다시 쓴다
    period_start: str | None = None  # 리포트 기간 [시작, 끝) ISO(12-07): 있으면 서버가 흐름·끊김·직전 비교를 계산해 요약 재료에 넣는다
    period_end: str | None = None
    reception: dict = {}
    change: dict = {}
    rows: list[dict] = []
    items: list[dict] = []  # 표에 넣은 물질 [{id, label, unit}](12-09: 7종 중 2종). 비우면 NOx·SOx
    other_items: dict = {}  # 표에 넣지 않은 물질 요약(sections.other_items). 기본 요약 줄과 AI 요약 재료


def _model_id() -> str:
    return "local-bridge" if os.environ.get("AGENT_LOCAL_BRIDGE_DIR") else (os.environ.get("AGENT_MODEL_ID") or "global.anthropic.claude-haiku-4-5-20251001-v1:0")


class ContinueRequest(BaseModel):
    """번호 폼을 채운 뒤 이어 실행(12-09, app/parts.py): 폼마다 카드 계획, 그 폼을 기다리던 단계(질문 답의 pending 그대로)."""

    filled: list[dict] = []  # [{part, plan: {card, args}}]
    pending: list[dict] = []  # [{part, tool, args, from_part}]


@app.post("/agent/continue")
def continue_parts(req: ContinueRequest, user: CurrentUser, conn: Annotated[object, Depends(get_conn)], docs: Annotated[object, Depends(get_docs)]) -> dict:
    """모델을 부르지 않는다: 폼 계획은 카드 실행과 같은 검사(card_runner), 기다리던 단계는 도구 실행(plan_call)."""
    from app.guardrail import get_guardrail
    from app.parts import continue_parts as cont
    from app.tools.card_runner import run_card as run
    from app.tools.core import PsycopgDb
    from app.tools.plan_call import TOOLS, Ctx, run_tool
    from app.tools.render import render

    db = PsycopgDb(conn)
    ctx = Ctx(db, _now_kst(), _favorites(db, user))
    pending = [w for w in req.pending if str(w.get("tool")) in TOOLS][:10]  # 화면이 보낸 단계: 아는 도구만, 몇 개까지만(검사는 run_tool이 한다)
    return cont(req.filled[:10], pending, run_plan=lambda plan: run(plan, ctx=lambda: ctx, docs=docs, guardrail=get_guardrail)[0],
                run_tool=lambda tool, args: run_tool(tool, args, ctx), render_fn=render)


@app.post("/agent/report/ai")
def report_ai(req: ReportAiRequest, user: CurrentUser, conn: Annotated[object, Depends(get_conn)], bedrock: Annotated[object, Depends(get_bedrock)]) -> dict:
    """PDF 'AI 요약' 상자(spec 322). 10초 안에 숫자 확인을 통과한 요약만 status=ok, 아니면 failed(PDF는 한 줄 상자). 예측은 판정 표에서."""
    from app import ratelimit
    from app.activity_log import emit
    from app.conversation_store import store_enabled
    from app.pricing import cost_usd_est
    from app.report_ai import summarize
    from app.tools.core import PsycopgDb

    sub = user.get("sub")
    limited = ratelimit.check(sub, conn, _now_kst(), use_db=store_enabled(sub))
    if limited:
        return {"status": "failed", "summary": "", "forecasts": {}, "error": "호출 상한"}
    t0 = time.perf_counter()
    out = summarize(req.model_dump(), PsycopgDb(conn), bedrock, _model_id(), _now_kst())
    tok = out.get("_tokens") or {}
    emit("agent_report_ai", sub=sub, status=out["status"], error=out.get("error") or None, n_stacks=len(req.rows), facts_chars=out.get("_facts_chars"),
         tokens_in=tok.get("in"), tokens_out=tok.get("out"), cost_usd_est=cost_usd_est(tok.get("in", 0), tok.get("out", 0)), bad_numbers=out.get("_bad"), cached=bool(out.get("cached")),
         ms=int((time.perf_counter() - t0) * 1000))
    return {k: v for k, v in out.items() if not k.startswith("_")}


@app.post("/agent/ask")
def ask_agent(req: AskRequest, user: CurrentUser, conn: Annotated[object, Depends(get_conn)], bedrock: Annotated[object, Depends(get_bedrock)]) -> dict:
    from app import ratelimit
    from app.chat import AskInput, ask
    from app.conversation_store import (
        load_context,
        open_conversation,
        store_enabled,
        summarize_answer,
        write_turn,
    )
    from app.docs_search import get_docsearch
    from app.guardrail import get_guardrail
    from app.tools.core import PsycopgDb

    sub = user.get("sub")
    limited = ratelimit.check(sub, conn, _now_kst(), use_db=store_enabled(sub), question=req.message)  # 사용자별 분당·하루 상한·잠깐 멈춤: 넘으면 모델을 부르지 않는다
    if limited:
        return {"status": "limited", "text": limited, "results": [], "trace": {"steps": [{"kind": "code", "stage": "호출 상한", "detail": limited}]}}
    db = PsycopgDb(conn)
    favorites = _favorites(db, user)
    selected = (req.context.selectedTarget or "").strip() or None
    opened, note, load = None, "", None
    history = req.history[-6:]  # 로컬(기록 저장 꺼짐): 화면이 보낸 직전 턴
    if store_enabled(sub):
        # 운영: 직전 대화는 서버 기록으로만 만든다(화면이 보낸 글은 버린다). 대화 열기는 막힌 질문도 기록하려고 먼저 하고,
        # 맥락 읽기는 입력 가드·가드레일을 통과한 뒤에 한다(12-06). 읽기가 실패하면 직전 대화 없이 답한다.
        history = []
        opened = open_conversation(conn, sub, req.conversation_id)
        note = "새 대화" if opened and opened[2] else ""

        def load() -> dict:
            nonlocal note
            got = load_context(conn, opened[0], opened[1], _now_kst().date()) if opened else None
            if got is None:
                note = "대화 기록 읽기 실패 → 직전 대화 없이 답함"
                return {}
            hist, memory, prev, seen_pairs = got
            note = f"서버 기록 {len(hist)}턴" + (" · 새 대화" if opened[2] else "")
            return {"history": hist, "memory": memory, "prev_target": prev, "shown_targets": seen_pairs}

    inp = AskInput(message=req.message, history=history, sub=sub, username=user.get("username"), selected=selected,
                   selection_changed=req.context.selectionChanged, prev_domain=(opened[1] or {}).get("last_domain") if opened else None)
    out = ask(inp, db=db, bedrock=bedrock, now=_now_kst(), favorites=favorites, guardrail=get_guardrail(), docs=get_docsearch(), load=load, model_id="local-bridge" if os.environ.get("AGENT_LOCAL_BRIDGE_DIR") else (os.environ.get("AGENT_MODEL_ID") or "global.anthropic.claude-haiku-4-5-20251001-v1:0"))
    ledger = out.pop("_ledger", {}) or {}
    from app import form_chain, loop_agent
    from app.chat import is_abuse

    if loop_agent.enabled():  # 폼·후보를 냈으면 채운 뒤 이어 답할 질문을 남긴다(다른 것을 물으면 앞의 것은 버린다)
        out["waiting"] = form_chain.waiting(req.message, out)
        if not store_enabled(sub):
            form_chain.keep_local(sub, out["waiting"], history)

    if is_abuse(out):  # 욕설로 막히거나 거절됨: 10분 안에 2번이면 1분 멈춤(12-07, Bedrock 낭비 줄이기)
        ratelimit.note_abuse(sub)
    if opened:
        cid, state, _ = opened
        status = str(out.get("status") or "")
        ok = write_turn(conn, cid, sub, state, question=req.message, selected=selected, source="ask", answer_text=out.get("text") or "",
                        evidence=summarize_answer(out, "ask"), status=status, want=_want_of((out.get("plan") or {}).get("card")),
                        request_id=ledger.get("request_id") or uuid.uuid4().hex[:12], route="blocked" if status in ("blocked", "smalltalk") else "ask",
                        latency_ms={"total": ledger.get("ms")}, tokens=ledger.get("tokens") or {}, interpretation=ledger.get("calls") or [])
        out["conversation_id"] = cid
        note += " · 저장 " + ("완료" if ok else "실패(답은 그대로)")
    if note:
        out.setdefault("trace", {"steps": []})["steps"].append({"kind": "code", "stage": "대화 기록", "detail": note})
    for k in ("waiting", "answered"):  # 서버만 쓴다
        out.pop(k, None)
    return out


@app.exception_handler(DbUnavailable)
def _db_unavailable(_request, exc: DbUnavailable):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=503, content={"detail": str(exc)})
