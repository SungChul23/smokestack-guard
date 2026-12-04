"""사용자 흉내 시나리오를 로컬 브릿지(모델 대신 하위 에이전트가 답함)로 돌리고, 불변 조건 위반과 대화 기록을 남긴다(2026-12-04).

평소에는 건너뛴다. 돌릴 때:
  SCENARIO_FILE=<시나리오 JSON> SCENARIO_BRIDGE=<다리 폴더> SCENARIO_OUT=<기록 JSONL> pytest tests/test_scenarios_bridge.py
시나리오 JSON: [{"id": "S01", "goal": "...", "steps": [{"ask": "..."}, {"replay": "last"}, {"load": "previous"}, {"new": true}]}]
- load previous: 바로 앞 시나리오의 대화를 불러온다(화면과 같이 GET 뒤 resume).
- replay last: 지금 대화에서 '표 다시 보기'가 있는 마지막 답의 첫 표.
판정: 코드로 확인되는 조건(test_invariants의 I2·I3·I4·I5)은 위반으로 적고, 답이 질문 뜻에 맞는지는 사람이 기록을 읽고 본다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.local_bridge import BridgeClient
from app.main import app, get_bedrock
from app.tools.core import PsycopgDb, stack_key_of, stack_label
from tests.test_invariants import ANSWER_AT, _form_opens, _labels_in, world  # noqa: F401 (world는 픽스처)

FILE, BRIDGE, OUT = os.environ.get("SCENARIO_FILE"), os.environ.get("SCENARIO_BRIDGE"), os.environ.get("SCENARIO_OUT")
pytestmark = pytest.mark.skipif(not (FILE and BRIDGE and OUT), reason="사용자 흉내 시나리오는 SCENARIO_FILE·SCENARIO_BRIDGE·SCENARIO_OUT을 줄 때만 돈다")


class Recording:
    def __init__(self, inner):
        self.inner, self.prompts, self.calls = inner, [], []

    def converse(self, **kw):
        resp = self.inner.converse(**kw)
        if "toolConfig" in kw and len(kw["messages"]) == 1:
            self.prompts.append(kw["messages"][0]["content"][0]["text"])
            self.calls.append([c["toolUse"] for c in resp["output"]["message"]["content"] if "toolUse" in c])
        return resp


def test_user_simulator_scenarios(world):  # noqa: F811
    client, pgdb = world
    db, conn = PsycopgDb(pgdb.conn), pgdb.conn
    model = Recording(BridgeClient(BRIDGE, wait=1800))
    app.dependency_overrides[get_bedrock] = lambda: model
    scenarios = json.loads(Path(FILE).read_text(encoding="utf-8"))
    out = Path(OUT).open("w", encoding="utf-8")
    violations, prev_cid = [], None
    for sc in scenarios:
        cid, before_resume = None, None
        for k, st in enumerate(sc["steps"]):
            rec = {"id": sc["id"], "step": k, **st}
            if "ask" in st:
                n0 = len(model.prompts)
                body = client.post("/agent/ask", json={"message": st["ask"], "context": {}, **({"conversation_id": cid} if cid else {})}).json()
                cid = body["conversation_id"]
                prompt = model.prompts[n0] if len(model.prompts) > n0 else ""
                calls = model.calls[n0] if len(model.calls) > n0 else []
                labels = _labels_in(prompt)
                bad = []
                if "선택한 대상" in prompt:
                    bad.append("I4 맥락에 화면 선택")
                if before_resume is not None:
                    bad += [f"I3 불러오기 전 질문이 맥락에: {q}" for q in before_resume if f"사용자: {q}" in prompt]
                    before_resume = None
                for c in calls:
                    name = str((c.get("input") or {}).get("name") or "")
                    if name and "".join(name.split()) in {"".join(x.split()) for x in labels}:
                        exact = [s["detail"] for s in body["trace"]["steps"] if s["detail"].startswith("직전 대상 그대로")]
                        if not exact:
                            bad.append(f"I2 맥락의 이름을 썼는데 정확 매칭 안 됨: {name}")
                        elif ":" in exact[0]:
                            key = stack_key_of(db, *exact[0].split(": ", 1)[1].split(":", 1))
                            if not key or "".join(stack_label(db, key).split()) != "".join(name.split()):
                                bad.append(f"I2 다른 대상으로 실행: {name} → {exact[0]}")
                if body.get("form") and not _form_opens(body["form"]["card"]):
                    bad.append(f"I5 폼 카드가 화면에 없음: {body['form']['card']}")
                rec.update(status=body.get("status"), calls=[[c["name"], c.get("input")] for c in calls], context_lists=labels[:12],
                           form=(body.get("form") or {}).get("card"), pick=bool(body.get("pick")), text=(body.get("text") or "")[:400],
                           trace=[s["detail"] for s in body["trace"]["steps"] if s["stage"] in ("대상", "폼 요청", "이어 보기") or s["detail"].startswith("직전 대상")][:4], bad=bad)
                violations += [f"{sc['id']}#{k} {b}" for b in bad]
            elif st.get("replay") and cid:
                msgs = client.get(f"/agent/conversations/{cid}").json()["messages"]
                cands = [m for m in msgs if m.get("replays")]
                if cands:
                    m = cands[-1]
                    body = client.post(f"/agent/conversations/{cid}/replay", json={"seq": m["seq"], "i": m["replays"][0]["i"]}).json()
                    rec.update(replayed=body["result"].get("title"), rows=[r.get("stack") or r.get("subject") or r.get("display_name") for r in body["result"]["rows"][:5]], note=body.get("note"))
                else:
                    rec.update(replayed=None)
            elif st.get("load") and prev_cid:
                cid = prev_cid
                before_resume = [m["text"] for m in client.get(f"/agent/conversations/{cid}").json()["messages"] if m["who"] == "user"]
                client.post(f"/agent/conversations/{cid}/resume")
                rec.update(loaded=cid)
            elif st.get("new"):
                cid = None
            conn.execute("UPDATE app.message SET created_at = %s WHERE created_at > %s", (ANSWER_AT, ANSWER_AT))
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
        prev_cid = cid
    out.close()
    assert not violations, violations
