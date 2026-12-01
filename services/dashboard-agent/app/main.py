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
    """카드 계획 실행. 검사·엔진 선택은 app/tools/card_runner.py, 카드 정의는 app/catalog/cards.json."""
    from app.guardrail import get_guardrail
    from app.tools.card_runner import run_card as run
    from app.tools.catalog import load
    from app.tools.core import PsycopgDb
    from app.tools.plan_call import Ctx
    from app.tools.render import render, render_details

    def ctx() -> Ctx:  # DB 카드일 때만 만든다
        db = PsycopgDb(conn)
        return Ctx(db, _now_kst(), _favorites(db, user))

    result, prep = run(req.plan, ctx=ctx, docs=docs, guardrail=get_guardrail)
    return {
        "result": result.to_dict(),
        "text": render(result),
        "details": render_details(result) if prep.engine == "db" else [],
        "engine": prep.engine,  # 화면의 'AI 요약' 표시(law_search만 모델을 부른다)
        "catalog_version": load().version,
    }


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
    history: list[dict] = []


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

        _bedrock_client = boto3.client("bedrock-runtime", region_name="ap-northeast-2", config=Config(read_timeout=40, connect_timeout=5, retries={"max_attempts": 2}))
    return _bedrock_client


@app.post("/agent/ask")
def ask_agent(req: AskRequest, user: CurrentUser, conn: Annotated[object, Depends(get_conn)], bedrock: Annotated[object, Depends(get_bedrock)]) -> dict:
    from app.chat import AskInput, ask
    from app.docs_search import get_docsearch
    from app.guardrail import get_guardrail
    from app.tools.core import PsycopgDb

    db = PsycopgDb(conn)
    favorites = _favorites(db, user)
    inp = AskInput(message=req.message, history=req.history[-6:], sub=user.get("sub"), username=user.get("username"),
                   selected=(req.context.selectedTarget or "").strip() or None, selection_changed=req.context.selectionChanged)
    return ask(inp, db=db, bedrock=bedrock, now=_now_kst(), favorites=favorites, guardrail=get_guardrail(), docs=get_docsearch(), model_id="local-bridge" if os.environ.get("AGENT_LOCAL_BRIDGE_DIR") else (os.environ.get("AGENT_MODEL_ID") or "global.anthropic.claude-haiku-4-5-20251001-v1:0"))


@app.exception_handler(DbUnavailable)
def _db_unavailable(_request, exc: DbUnavailable):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=503, content={"detail": str(exc)})
