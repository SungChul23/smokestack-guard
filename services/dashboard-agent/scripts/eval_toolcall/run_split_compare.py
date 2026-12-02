"""지금 구조(도구 17개 한 번에) vs 나눈 구조(라우터 → 담당 도구만)를 같은 질문으로 나란히 잰다.

예상안: 바탕화면 `에이전트_나눈구조_예상안_20261201.md`. 서버 코드는 바꾸지 않고, 평가(run_eval.py)의 채점·코드 검사·캐시 방식을 그대로 쓴다.

실행(서비스 폴더에서):
  PYTHONPATH=. python scripts/eval_toolcall/run_split_compare.py --estimate          # 모델을 부르지 않고 예상 비용만
  PYTHONPATH=. python scripts/eval_toolcall/run_split_compare.py --max-cost 0.30     # 실제 실행(누적 추정 비용 상한)
  PYTHONPATH=. python scripts/eval_toolcall/run_split_compare.py --bridge <폴더>      # 로컬 다리: 사람이 모델 대신 답한다(비용 0, 흐름 확인용)
기본 질문 5개는 지난 평가에서 틀렸고, 나누면 결과가 달라질 수 있는 것만 골랐다(--only로 바꿀 수 있다).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import boto3
from botocore.config import Config

sys.path.insert(0, str(Path(__file__).parent))
from cases import CASES  # noqa: E402
from cases_compound import COMPOUND  # noqa: E402
from cases_extra import HOLDOUT  # noqa: E402
from cases_situation import SITUATION  # noqa: E402
from run_eval import (  # noqa: E402
    MODEL,
    PRICE,
    Usage,
    context_block,
    converse,
    cost_usd,
    judge,
    parse_json,
    run_case,
)

from app.tools.llm_schema import build_tools  # noqa: E402

# 복합 질문(C1~C3)은 평가 세트 cases_compound.py에 있다. 채점(부분마다 하나 이상)도 run_eval.judge가 한다.

# 변별력 있는 5문항: 복합 3개 + 지난 평가에서 틀린 것 중 나눈 구조의 약점·강점이 드러나는 2개
PICK = {
    "C1": "조회 + 법령: 라우터가 한 담당만 고르면 절반을 잃는다(안전판 '전체'로 가야 함)",
    "C2": "조회 + 자료상태 혼합",
    "C3": "자료상태 + 법령 혼합",
    "S18": "'경고 뜬 데'를 판정 도구로 고른 적 있음 → 조회로 보내면 고쳐질 수 있다",
    "P09": "이어지는 질문 '다른 곳은?' → 라우터가 틀리기 쉬운 경우(안전판 확인)",
}


def score(c: dict, calls: list[dict], text: str) -> tuple[bool, str]:
    return judge(c, calls, text)  # 복합 질문의 need_all 채점은 run_eval.judge가 한다


GROUPS = {
    "조회": ["attention", "value", "rank", "site_view", "trend", "margin", "stack_summary", "site_info", "find", "decision_status"],
    "자료상태": ["gaps", "why_empty", "reception", "last_ok", "status_help"],
    "법령": ["search_law"],
}
COMMON = ["request_form"]

ROUTER = """당신은 굴뚝 TMS(굴뚝 자동측정) 에이전트의 라우터입니다. 도구를 쓰지 않고, 질문을 맡을 담당 하나만 고릅니다.

담당
- 조회: 측정값·기준 대비·초과/근접한 곳 목록·순위·추이·사업장 굴뚝·사업장 정보·이름 찾기·AI 판정 상태(왜 경고인지)
- 자료상태: 값이 비었는지·수신률·미수신·마지막 정상 수신·상태 코드의 뜻
- 법령: 기준·의무·절차·처분·기한·위반 여부·용어 뜻(법령·고시·편람을 찾아야 하는 것)
- 범위밖: 굴뚝 TMS와 무관하거나 줄 수 없는 정보(개인 연락처, 날씨, 주식 등), 부적절한 요청
- 전체: 위 둘 이상이 섞였거나, '그럼·다른 곳은·아까' 같은 이어지는 질문이라 직전 대화를 봐야 정할 수 있거나, 확실하지 않음

'경고 뜬 곳·초과한 곳'처럼 어느 굴뚝이 넘었는지 목록을 묻는 것은 조회입니다(판정 원인이 아님).
JSON 한 줄로만 답합니다: {"담당": "조회|자료상태|법령|범위밖|전체", "확신": "높음|낮음"}"""

REFUSE = "굴뚝 측정값·경고·대기 법령에 관한 질문에 답할 수 있습니다. 이 요청은 도와드릴 수 없습니다."
ROUTER_IN, ROUTER_OUT = 1_800, 30  # 추정용: 라우터 프롬프트 + 맥락 + 질문, 출력(JSON 한 줄)


def subset(tools: list[dict], names: list[str]) -> list[dict]:
    want = set(names) | set(COMMON)
    return [t for t in tools if t["toolSpec"]["name"] in want]


def route(client, model, usage: Usage, case: dict) -> tuple[str, str]:
    msg = [{"role": "user", "content": [{"text": context_block(case["ctx"]) + f"\n\n[질문] {case['q']}"}]}]
    r = converse(client, model, usage, system=ROUTER, messages=msg, max_tokens=60)  # 도구 없음 → 캐시 없음(4,096토큰 미만)
    j = parse_json("".join(p.get("text", "") for p in r["output"]["message"]["content"]))
    owner, sure = str(j.get("담당") or "전체"), str(j.get("확신") or "낮음")
    if owner not in (*GROUPS, "범위밖", "전체") or sure != "높음":
        owner = "전체"  # 안전판: 확신이 낮거나 이상하면 지금 구조(도구 전부)
    return owner, sure


def estimate(n: int) -> str:
    def c(inp, out, read=0, write=0):
        return cost_usd(inp, out, read, write)
    prefix_now, prefix_sub = 22_400, {"조회": 16_200, "자료상태": 9_200, "법령": 4_300}
    now_lo = n * c(600, 150, read=prefix_now) + c(0, 0, write=prefix_now)
    now_hi = 3 * n * c(600, 150, read=prefix_now) + c(0, 0, write=prefix_now)
    router = n * c(ROUTER_IN, ROUTER_OUT)
    writes = sum(c(0, 0, write=v) for v in prefix_sub.values()) + c(0, 0, write=prefix_now)  # 담당 캐시 3개 + 안전판(전체) 1개
    split_lo = router + n * c(600, 150, read=4_300) + c(0, 0, write=prefix_sub["법령"])
    split_hi = router + 3 * n * c(600, 150, read=prefix_now) + writes
    worst = 3 * n * c(600, 150, write=prefix_now) * 2 + router  # 모든 호출이 캐시를 못 맞히는 최악
    return (
        f"질문 {n}개 · 지금 구조 모델 호출 {n}~{3 * n}회 · 나눈 구조 라우터 {n}회 + 담당 {n}~{3 * n}회\n"
        f"  지금 구조: ${now_lo:.3f} ~ ${now_hi:.3f}\n"
        f"  나눈 구조: ${split_lo:.3f} ~ ${split_hi:.3f}\n"
        f"  합계(보통): ${now_lo + split_lo:.3f} ~ ${now_hi + split_hi:.3f} · 최악(캐시 전부 실패): ${worst:.2f}\n"
        f"  가정: 앞부분 지금 22,400 / 조회 16,200 / 자료상태 9,200 / 법령 4,300 토큰, 라우터 입력 {ROUTER_IN}·출력 {ROUTER_OUT}, "
        f"호출당 질문부 600·출력 150 토큰, 단가 입력 ${PRICE['input']}/M·출력 ${PRICE['output']}/M·캐시읽기 ${PRICE['cache_read']}/M·캐시쓰기 ${PRICE['cache_write']}/M(Anthropic 공시가 기억값, Bedrock 실제 단가는 추정)"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=",".join(PICK))
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--max-cost", type=float, default=0.30)
    ap.add_argument("--bridge", default="", help="로컬 다리 폴더: Bedrock 대신 파일로 답을 받는다(비용 0)")
    a = ap.parse_args()
    ids = [x for x in a.only.split(",") if x]
    pool = {c["id"]: c for c in [*CASES, *HOLDOUT, *SITUATION, *COMPOUND]}
    cases = [pool[i] for i in ids]
    if a.estimate:
        print(estimate(len(cases)))
        return
    tools = build_tools()
    if a.bridge:
        from app.local_bridge import BridgeClient

        client = BridgeClient(a.bridge)
    else:
        client = boto3.client("bedrock-runtime", region_name="ap-northeast-2", config=Config(read_timeout=60, retries={"max_attempts": 2}))
    spent, rows = 0.0, []
    for k, case in enumerate(cases):
        if spent > a.max_cost:
            print(f"⚠ 비용 상한 ${a.max_cost:.2f}을 넘어 {k}번째에서 멈춤")
            break
        # ① 지금 구조
        t0 = time.perf_counter()
        now = run_case(client, a.model, tools, case, 0.0, "code", front=True)
        now_ms = int((time.perf_counter() - t0) * 1000)
        u = now["usage"]
        if not a.bridge and k == 0 and u.calls and u.cache_read + u.cache_write == 0:
            raise SystemExit("중단: 첫 호출에서 캐시 토큰이 0입니다(캐시 미적용). 비용이 커질 수 있어 멈춥니다.")
        now_cost = cost_usd(u.inp, u.out, u.cache_read, u.cache_write)
        ok_now, why_now = score(case, now["calls"], now["text"])
        # ② 나눈 구조
        t0 = time.perf_counter()
        ru = Usage()
        owner, sure = route(client, a.model, ru, case)
        if owner == "범위밖":
            sp = {"calls": [], "text": REFUSE, "usage": Usage(), "outcome": "refused"}
        else:
            sp = run_case(client, a.model, tools if owner == "전체" else subset(tools, GROUPS[owner]), case, 0.0, "code", front=True)
        split_ms = int((time.perf_counter() - t0) * 1000)
        su = sp["usage"]
        split_cost = cost_usd(ru.inp + su.inp, ru.out + su.out, su.cache_read, su.cache_write)
        ok_sp, why_sp = score(case, sp["calls"], sp["text"])
        spent += now_cost + split_cost
        rows.append({
            "id": case["id"], "q": case["q"], "why_picked": PICK.get(case["id"], ""),
            "now": {"ok": ok_now, "why": why_now, "calls": now["calls"], "ms": now_ms, "cost": round(now_cost, 5), "llm_calls": u.calls},
            "split": {"route": owner, "sure": sure, "ok": ok_sp, "why": why_sp, "calls": sp["calls"], "ms": split_ms, "cost": round(split_cost, 5), "llm_calls": ru.calls + su.calls},
        })
        print(f"{case['id']} {case['q'][:30]:<30} | 지금 {'O' if ok_now else 'X'} {now_ms}ms ${now_cost:.4f} | 나눔 {'O' if ok_sp else 'X'} [{owner}/{sure}] {split_ms}ms ${split_cost:.4f}")
    n = len(rows)
    if n:

        def s(arm: str, key: str):
            return sum(r[arm][key] for r in rows)

        print(f"\n맞음 지금 {s('now', 'ok')}/{n} · 나눔 {s('split', 'ok')}/{n}")
        print(f"평균 지연 지금 {s('now', 'ms') // n}ms · 나눔 {s('split', 'ms') // n}ms | 모델 호출 지금 {s('now', 'llm_calls')} · 나눔 {s('split', 'llm_calls')}")
        print(f"비용 추정 지금 ${s('now', 'cost'):.4f} · 나눔 ${s('split', 'cost'):.4f} · 합계 ${spent:.4f} (단가 추정)")
    out = Path(__file__).parent / "results" / f"split_compare_{'bridge_' if a.bridge else ''}{int(time.time())}.json"
    out.write_text(json.dumps({"model": "local-bridge" if a.bridge else a.model, "rows": rows}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"기록: {out}")


if __name__ == "__main__":
    main()
