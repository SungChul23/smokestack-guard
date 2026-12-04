"""불변 조건 시험(2026-12-04): 질문·카드·표 다시 보기·불러오기·새 대화를 무작위 순서로 섞어 수백 번 돌려도 항상 지켜져야 하는 것.

경우를 하나씩 떠올려 막는 대신, '무엇이 무엇을 가리키나'가 깨지는 유형을 조건으로 적고 동작 순서는 무작위로 만든다.
모델은 가짜(RandomModel): 맥락에 보인 이름·목록을 골라 그럴듯한 도구 호출을 한다(비용 0). 시드가 고정이라 실패는 재현된다.

조건
- I1 대상 id ↔ 정식 이름 왕복이 같은 굴뚝(겹치는 번호 '1-2' 포함). 같은 번호가 둘인 첫째는 이름만으로는 그 굴뚝이 든 후보로 되묻는다
- I2 모델이 맥락에 보인 이름(직전 대상·보여 준 대상·다시 본 표)을 그대로 쓰면 해석 없이 그 대상으로 실행
- I3 불러온(resume) 뒤 첫 질문의 맥락에 불러오기 전 질문이 없다
- I4 맥락에 화면 선택이 없다
- I5 폼의 카드는 화면 카탈로그로 열린다(카드 id 또는 별칭)
- I6 표 다시 보기의 행 순서 = 기록의 '보여 준 대상'(같은 자료일 때)
- I7 대화 기록의 턴 번호가 빠지거나 겹치지 않는다
- I8 서버 오류(500)가 없다(시험 클라이언트가 예외를 그대로 올린다)
- I9 대화 상태의 직전 대상에는 id가 있다(이름으로 해석되는 대상인데 id 없이 남지 않는다)
"""

from __future__ import annotations

import json
import os
import random
import re

import pytest
from fastapi.testclient import TestClient

from app.auth import require_member
from app.db import get_conn
from app.main import app, get_bedrock
from app.tools import catalog as C
from app.tools.core import PsycopgDb, site_screen_codes, stack_key_of, stack_label, target_of
from app.tools.plan_call import Ctx, resolve_scope
from tests.conftest import NOW
from tests.test_chat import say, use

DUP = "S3지역|S3사업장|1b"  # 마바제철 두 번째 '1번'(겹치는 번호: 화면 '1-2')
ANSWER_AT = "2026-11-12 11:40+09"  # 시험 자료의 '지금'(AGENT_FIXED_NOW). 저장 시각을 맞춰 다시 보기가 같은 자료를 본다
NAMES = ["가나에너지 1번 굴뚝", "가나에너지(주) 굴뚝 2", "다라화학 1번", "마바제철 1-2번 굴뚝", "마바제철 굴뚝 1", "사아정유 1번"]
LIST_LINE = re.compile(r"(?:보여 준 대상: |\[다시 본 표 \d\] .*? 기준 · )(.+)")


@pytest.fixture
def world(pgdb, monkeypatch):
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.delenv("AGENT_CONVERSATION_STORE", raising=False)
    monkeypatch.setenv("AGENT_FIXED_NOW", NOW.isoformat(timespec="minutes"))
    pgdb.conn.execute("INSERT INTO ref.stack (stack_key, area_nm, fact_manage_nm, stack_code, source) VALUES (%s,'S3지역','S3사업장','1','site_list') ON CONFLICT DO NOTHING", (DUP,))
    app.dependency_overrides[get_conn] = lambda: pgdb.conn
    app.dependency_overrides[require_member] = lambda: {"sub": "user-inv", "username": "inv"}
    try:
        yield TestClient(app), pgdb
    finally:
        app.dependency_overrides.clear()
        pgdb.conn.execute("DELETE FROM ref.stack WHERE stack_key = %s", (DUP,))


def _labels_in(prompt: str) -> list[str]:
    """맥락에 보인 이름: [직전 대상], 보여 준 대상·다시 본 표의 'N. 이름'."""
    out = [m.group(1).strip() for m in re.finditer(r"\[직전 대상\] (.+)", prompt)]
    for m in LIST_LINE.finditer(prompt):
        out += [x.strip() for x in re.findall(r"\d+\. (.+?)(?: \([\d.]+\))?(?= / | · | \(\d\) |$)", m.group(1))]
    return [x for x in out if x]


class RandomModel:
    """맥락을 읽고 그럴듯한 도구 호출을 무작위로 한다. 맥락에 보인 이름을 쓸 때는 그 이름을 기록해 I2를 확인한다."""

    def __init__(self, rng: random.Random):
        self.rng, self.prompts, self.used_label = rng, [], None

    def converse(self, **kw):
        if "toolConfig" not in kw:  # 연결 요약·법령 요약
            return say("요청하신 결과를 아래에 차례로 보여 드립니다.")
        msgs = kw["messages"]
        if len(msgs) > 1:  # 도구 결과를 본 뒤(재시도 포함)
            return say("끝")
        prompt = msgs[0]["content"][0]["text"]
        self.prompts.append(prompt)
        labels = _labels_in(prompt)
        r, self.used_label = self.rng.random(), None
        if labels and r < 0.35:
            self.used_label = self.rng.choice(labels)
            tool = self.rng.choice(["value", "trend", "decision_status", "stack_summary"])
            return use((tool, {"scope": "stack_named", "name": self.used_label}))
        pool = [
            ("value", {"scope": "stack_named", "name": self.rng.choice(NAMES), "period": "latest"}),
            ("rank", {"scope": "national", "period": "yesterday"}),
            ("rank", {"scope": "national", "period": "yesterday", "then": {"tool": self.rng.choice(["trend", "decision_status"]), "pick": self.rng.randint(1, 3)}}),
            ("forecast", {"scope": "national", "then": {"tool": "decision_status", "pick": 1, "view": self.rng.choice(["status", "cause"])}}),
            ("decision_status", {"scope": "site_named", "name": "가나에너지"}),
            ("request_form", {"card": self.rng.choice(["value", "decision_status", "trend", "forecast"]), "missing": ["name"], "known": {"view": "cause"} if self.rng.random() < 0.5 else {}}),
            ("value", {"scope": "stack_selected"}),  # 스키마 위반 → 1회 재시도
            ("attention", {"condition": "exceed", "period": "latest"}),
            ("site_view", {"scope": "site_named", "name": "마바제철"}),
        ]
        if self.rng.random() < 0.08:
            return say("굴뚝 측정값과 법령을 물어볼 수 있습니다.")
        return use(self.rng.choice(pool))


def _check_roundtrip(db) -> None:
    """I1: 모든 굴뚝의 id → 정식 이름 → (이름 해석) → 같은 굴뚝, 화면 번호 → 같은 굴뚝."""
    ctx = Ctx(db, NOW, [])
    for site in [r["site_id"] for r in db.query("SELECT DISTINCT site_id FROM ref.v_stack WHERE site_id IS NOT NULL")]:
        for code, key in site_screen_codes(db, site):
            assert stack_key_of(db, site, code) == key and target_of(db, key) == f"{site}:{code}"
            scope = resolve_scope(ctx, {"scope": "stack_named", "name": stack_label(db, key)}, "value", want="stack")
            options = [o["id"] for o in ((getattr(scope, "needs", None) or {}).get("options") or [])]
            # 같은 번호가 둘인 첫째('굴뚝 1')는 이름만으로는 되묻는다(그 굴뚝이 후보에 있어야 한다). 맥락에 보인 이름은 대화 쪽 정확 매칭이 id로 잇는다(I2)
            assert getattr(scope, "stack_key", None) == key or f"{site}:{code}" in options, (key, stack_label(db, key), scope)


def _form_opens(card: str) -> bool:
    cat = C.load()
    return card in cat.cards or card in {k for k in cat.aliases if not k.startswith("$")}


@pytest.mark.parametrize("seed", range(int(os.environ.get("INV_SEEDS", "40"))))  # 깊게 찾을 때: INV_SEEDS=300
def test_random_sequences_keep_the_invariants(world, seed):
    client, pgdb = world
    db, rng, conn = PsycopgDb(pgdb.conn), random.Random(seed), pgdb.conn
    if seed == 0:
        _check_roundtrip(db)
    model = RandomModel(rng)
    app.dependency_overrides[get_bedrock] = lambda: model
    cid: str | None = None
    asked: dict[str, list[str]] = {}  # 대화 → 질문 글(불러오기 확인용)
    resumed_before: dict[str, list[str]] = {}  # 불러온 대화 → 불러오기 전 질문들(I3)
    for step in range(int(os.environ.get("INV_STEPS", "14"))):
        action = rng.choices(["ask", "card", "replay", "load", "new"], weights=[6, 2, 2, 1.5, 1])[0]
        where = f"seed={seed} step={step} action={action}"
        if action == "ask":
            q = rng.choice(["지금 값", "그럼 SOx는?", "그 표 2위 추이", "어제 순위", "곧 넘을 곳", "왜 경고야", "이 굴뚝 값"]) + f" #{step}"
            n0 = len(model.prompts)
            body = client.post("/agent/ask", json={"message": q, "context": {"selectedTarget": "S1:1"}, **({"conversation_id": cid} if cid else {})}).json()
            cid = body["conversation_id"]
            prompt = model.prompts[n0] if len(model.prompts) > n0 else ""
            assert "선택한 대상" not in prompt, where  # I4
            if cid in resumed_before:  # I3: 불러온 뒤 맥락에 불러오기 전 질문이 없다
                assert not [old for old in resumed_before.pop(cid) if f"사용자: {old}" in prompt], where
            if model.used_label:  # I2
                steps = [s["detail"] for s in body["trace"]["steps"] if s["detail"].startswith("직전 대상 그대로")]
                assert steps, (where, model.used_label, [s["detail"] for s in body["trace"]["steps"]][:6], conn.execute("SELECT state FROM app.conversation WHERE conversation_id = %s", (cid,)).fetchone()["state"].get("last_target"))
                target = steps[0].split(": ", 1)[1]
                if ":" in target:
                    key = stack_key_of(db, *target.split(":", 1))
                    assert key and "".join(stack_label(db, key).split()) == "".join(model.used_label.split()), (where, model.used_label, target)
                else:  # 사업장 대상('○○(사업장)')
                    name = db.query("SELECT display_name FROM ref.site WHERE site_id = %s", [target])[0]["display_name"]
                    assert model.used_label.replace("(사업장)", "").strip() == name, (where, model.used_label, target)
            if body.get("form"):  # I5
                assert _form_opens(body["form"]["card"]), (where, body["form"]["card"])
            asked.setdefault(cid, []).append(q)
        elif action == "card":
            plan = rng.choice([
                {"card": "decision", "args": {"scope": "stack_selected", "target": rng.choice(["S1:1", "S3:1-2"]), "pollutant": "nox"}},
                {"card": "trend", "args": {"scope": "stack_selected", "target": rng.choice(["S1:1", "S3:1-2", "S3:1"])}},
                {"card": "forecast", "args": {"scope": "national"}},
                {"card": "rank", "args": {"scope": "national"}},
            ])
            r = client.post("/agent/card", json={"plan": plan, "source": "drawer", "summary": "카드", **({"conversation_id": cid} if cid else {})})
            assert r.status_code == 200, (where, r.text)
            cid = r.json().get("conversation_id") or cid
            nxt = r.json().get("next")
            if nxt:
                assert C.prepare(nxt["plan"]).status == "ok", where
        elif action == "replay" and cid:
            msgs = client.get(f"/agent/conversations/{cid}").json()["messages"]
            cands = [m for m in msgs if m.get("replays")]
            if cands:
                m = rng.choice(cands)
                i = rng.choice(m["replays"])["i"]
                body = client.post(f"/agent/conversations/{cid}/replay", json={"seq": m["seq"], "i": i}).json()
                ev = conn.execute("SELECT evidence FROM app.message WHERE conversation_id = %s AND seq = %s", (cid, m["seq"])).fetchone()["evidence"]
                want = ev["replays"][i].get("shown_ids") or []
                got = [r.get("stack_key") or r.get("site_id") for r in body["result"]["rows"]][: len(want)]
                assert got == want, (where, got, want)  # I6
        elif action == "load":
            items = client.get("/agent/conversations").json()["items"]
            others = [x["conversation_id"] for x in items if x["conversation_id"] != cid]
            if others:
                cid = rng.choice(others)
                assert client.get(f"/agent/conversations/{cid}").status_code == 200, where
                assert client.post(f"/agent/conversations/{cid}/resume").json() == {"ok": True}, where
                resumed_before[cid] = list(asked.get(cid, []))
        elif action == "new":
            cid = None
        conn.execute("UPDATE app.message SET created_at = %s WHERE created_at > %s", (ANSWER_AT, ANSWER_AT))  # 저장 시각 = 시험의 '지금'
    for r in conn.execute("SELECT conversation_id, state FROM app.conversation WHERE user_sub = 'user-inv'").fetchall():  # I9: 직전 대상은 id가 있다(이름이 정말 없는 대상일 때만 예외)
        last = (r["state"] or {}).get("last_target") or {}
        if last and not last.get("id"):
            scope = resolve_scope(Ctx(db, NOW, []), {"scope": "stack_named", "name": last["label"]}, "value", want="any")
            assert not getattr(scope, "stack_key", None) and not getattr(scope, "site_ids", None), (seed, last)
    for c in {r["conversation_id"] for r in conn.execute("SELECT conversation_id FROM app.conversation WHERE user_sub = 'user-inv'").fetchall()}:  # I7
        seqs = [r["seq"] for r in conn.execute("SELECT seq FROM app.message WHERE conversation_id = %s ORDER BY seq", (c,)).fetchall()]
        assert seqs == list(range(len(seqs))) and len(seqs) % 2 == 0, (seed, c, seqs)
    mine = "(SELECT conversation_id FROM app.conversation WHERE user_sub = 'user-inv')"
    for table in ("app.query_log", "app.message"):
        conn.execute(f"DELETE FROM {table} WHERE conversation_id IN {mine}")
    conn.execute("DELETE FROM app.conversation WHERE user_sub = 'user-inv'")
    json.dumps(seed)
