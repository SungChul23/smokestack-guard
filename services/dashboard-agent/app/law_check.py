"""법령 부분 확인(12-11): 섞인 질문에서 법령이 빠지지 않게 하는 안전망.

반복형 에이전트가 첫 차례에 측정값 도구만 부르고 법령은 부르지 않았을 때, 사용자의 말에 법령 부분이 있는지 한 번 묻는다.
있으면 부르는 쪽(app/loop_agent)이 '법령이 남았다'고 표시하고, 남은 조회 장치가 메인에게 법령을 찾게 한다(검색은 메인이 한 번만).
- 12-11 실측: 처음에는 코드가 그 부분으로 직접 찾았는데, 메인이 다음 차례에 또 찾아 법령이 두 번 붙었고 상황 칸 없는 검색이라 질도 낮았다(X1·X3).

- 배경: 12-11 구조 비교 실측에서 섞인 질문(가장 초과한 굴뚝 + 몇 시간이면 벌금)은 구조와 관계없이 법령 부분이 빠졌다.
  메인이 data_query의 asked 칸을 비워 남은 조회(left)가 생기지 않았다. 같은 날 이 확인만 떼어 25문항을 재 보니 25/25 맞았다
  (섞임 5/5 있음, 측정값만 12/12 없음, 법령만 8/8 있음). 결과: specs/d-analytics/326-agent-orchestration/backlog-20261208.md
- 비용: 호출 한 번에 입력 약 1,100토큰(캐시 최소 길이 아래라 캐시 없음), 출력 수십 토큰. 약 $0.0013(추정).
- 끄는 법: LAW_CHECK=0.
"""

from __future__ import annotations

import os
from typing import Any

SYSTEM = (
    "너는 굴뚝 자동측정(TMS) 운영 도우미의 질문 검사기다. 사용자의 말에 법령·고시·규정에 정해진 것을 묻는 부분이 있는지만 본다. 답하지 않는다.\n"
    "법령 부분: 벌금·과태료·부과금·처분·처벌·불이익, 해야 할 의무·신고·보고, 법이 정한 기준·절차·검사 주기.\n"
    "법령 부분이 아닌 것: 측정값·순위·추이·초과한 곳·미수신·예측, 서비스 화면과 말뜻, 보고서 만들기."
)
TOOL = {"toolSpec": {"name": "law_part", "description": "법령 부분이 있는지와 그 부분.",
                     "inputSchema": {"json": {"type": "object", "properties": {
                         "has": {"type": "boolean", "description": "법령 부분이 있으면 true."},
                         "part": {"type": "string", "description": "있으면 사용자가 물은 법령 부분만 한 문장으로. 없으면 빈 글."}},
                         "required": ["has", "part"]}}}}
MAX_TOKENS = 120


def enabled() -> bool:
    return os.environ.get("LAW_CHECK", "1") != "0"


def check(bedrock: Any, model_id: str, text: str) -> tuple[str, dict[str, int]]:
    """(법령 부분 한 문장, 사용량). 없으면 빈 글. 실패는 부르는 쪽이 잡는다(안전망이라 막지 않는다)."""
    resp = bedrock.converse(modelId=model_id, system=[{"text": SYSTEM}], messages=[{"role": "user", "content": [{"text": text}]}],
                            inferenceConfig={"maxTokens": MAX_TOKENS, "temperature": 0},
                            toolConfig={"tools": [TOOL], "toolChoice": {"tool": {"name": "law_part"}}})
    u = resp.get("usage") or {}
    used = {"in": int(u.get("inputTokens", 0)), "out": int(u.get("outputTokens", 0))}
    got = next((p["toolUse"].get("input") or {} for p in resp["output"]["message"]["content"] if "toolUse" in p), {})
    part = str(got.get("part") or "").strip()
    return (part or text) if got.get("has") is True else "", used
