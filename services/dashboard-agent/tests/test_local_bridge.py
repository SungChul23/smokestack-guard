"""로컬 다리: 요청을 파일로 내놓고, 응답 파일이 생기면 그대로 돌려준다."""

from __future__ import annotations

import json
import threading
import time

import pytest

from app.local_bridge import BridgeClient, bridge_from_env


def test_converse_writes_a_request_and_returns_the_answer_file(tmp_path):
    answer = {"output": {"message": {"role": "assistant", "content": [{"text": "안녕하세요"}]}}, "stopReason": "end_turn", "usage": {"inputTokens": 0, "outputTokens": 0}}

    def reply():
        for _ in range(100):
            if (tmp_path / "req_0001.json").exists():
                (tmp_path / "res_0001.json").write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
                return
            time.sleep(0.02)

    t = threading.Thread(target=reply)
    t.start()
    out = BridgeClient(tmp_path, wait=5, poll=0.02).converse(modelId="m", messages=[{"role": "user", "content": [{"text": "질문"}]}])
    t.join()
    assert out == answer
    assert json.loads((tmp_path / "req_0001.json").read_text(encoding="utf-8"))["messages"][0]["content"][0]["text"] == "질문"


def test_numbers_continue_and_no_answer_times_out(tmp_path):
    (tmp_path / "req_0007.json").write_text("{}", encoding="utf-8")
    with pytest.raises(TimeoutError, match="res_0008"):
        BridgeClient(tmp_path, wait=0.1, poll=0.02).converse(modelId="m")


def test_parallel_requests_get_distinct_numbers_and_whole_files(tmp_path):
    """평가 --workers처럼 여러 스레드가 한 다리를 함께 써도 번호가 겹치거나 파일이 깨지지 않는다."""
    client = BridgeClient(tmp_path, wait=0.3, poll=0.02)

    def ask(i):
        try:
            client.converse(modelId="m", messages=[{"role": "user", "content": [{"text": f"질문 {i} " + "가" * 5000}]}])
        except TimeoutError:
            pass

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    reqs = sorted(tmp_path.glob("req_*.json"))
    assert len(reqs) == 8
    texts = {json.loads(p.read_text(encoding="utf-8"))["messages"][0]["content"][0]["text"].split()[1] for p in reqs}
    assert texts == {str(i) for i in range(8)}


def test_bridge_is_off_without_the_env_var(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENT_LOCAL_BRIDGE_DIR", raising=False)
    assert bridge_from_env() is None
    monkeypatch.setenv("AGENT_LOCAL_BRIDGE_DIR", str(tmp_path))
    assert isinstance(bridge_from_env(), BridgeClient)
