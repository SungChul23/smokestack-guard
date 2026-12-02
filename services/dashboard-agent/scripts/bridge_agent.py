"""로컬 다리를 다른 에이전트(예: Claude Haiku 하위 에이전트)가 모델 대신 답할 때 쓰는 도우미.

  python scripts/bridge_agent.py <다리 폴더> next [기다릴 초]   가장 오래된 미응답 요청을 짧게 보여 준다(없으면 기다린다)
  python scripts/bridge_agent.py <다리 폴더> answer <번호> '<json>'
       json: {"text": "글 답"}  또는  {"tools": [["도구", {칸}], ...], "text": "(선택) 함께 쓸 글"}

시스템 프롬프트·도구 정의는 길어서 처음 보일 때 <다리 폴더>/_ref/ 에 한 번 저장하고, 요청에는 그 이름(해시)만 보여 준다.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path


def _h(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:8]


def _pending(d: Path) -> list[Path]:
    return [p for p in sorted(d.glob("req_*.json")) if not (d / p.name.replace("req_", "res_")).exists()]


def show(d: Path, wait: float) -> None:
    deadline = time.monotonic() + wait
    while not _pending(d):
        if time.monotonic() > deadline:
            print("DONE: 기다리는 요청 없음")
            return
        time.sleep(0.5)
    req = _pending(d)[0]
    r = json.loads(req.read_text(encoding="utf-8"))
    ref = d / "_ref"
    ref.mkdir(exist_ok=True)
    system = "".join(s.get("text", "") for s in r.get("system", []))
    tools = [t for t in (r.get("toolConfig") or {}).get("tools", []) if "toolSpec" in t]
    sk, tk = f"system_{_h(system)}.txt", f"tools_{_h(tools)}.json"
    new = []
    if not (ref / sk).exists():
        (ref / sk).write_text(system, encoding="utf-8")
        new.append(sk)
    if tools and not (ref / tk).exists():
        (ref / tk).write_text(json.dumps([t["toolSpec"] for t in tools], ensure_ascii=False, indent=1), encoding="utf-8")
        new.append(tk)
    print(f"REQ {req.stem[4:]} | 시스템 {sk} | 도구 {tk if tools else '없음(글로만 답함)'} ({len(tools)}개: {', '.join(t['toolSpec']['name'] for t in tools)})")
    if new:
        print(f"!! 처음 보는 참고 파일: {', '.join(str(ref / n) for n in new)} — 먼저 읽고 답하십시오")
    for m in r.get("messages", []):
        for c in m["content"]:
            if "text" in c:
                print(f"[{m['role']}] {c['text']}")
            elif "toolUse" in c:
                print(f"[{m['role']}] 도구 호출 {c['toolUse']['name']} {json.dumps(c['toolUse']['input'], ensure_ascii=False)}")
            elif "toolResult" in c:
                body = " ".join(x.get("text", "") for x in c["toolResult"].get("content", []))
                print(f"[{m['role']}] 도구 결과({c['toolResult'].get('status', 'ok')}) {body[:1500]}")


def answer(d: Path, num: str, payload: str) -> None:
    req = d / f"req_{int(num):04d}.json"
    res = d / f"res_{int(num):04d}.json"
    if not req.exists() or res.exists():
        print(f"건너뜀: {req.name}가 없거나 이미 답함")
        return
    j = json.loads(payload)
    content = []
    if j.get("text"):
        content.append({"text": j["text"]})
    for i, (name, args) in enumerate(j.get("tools") or []):
        content.append({"toolUse": {"toolUseId": f"b{int(num)}_{i}", "name": name, "input": args}})
    if not content:
        content = [{"text": ""}]
    body = {"output": {"message": {"role": "assistant", "content": content}}, "stopReason": "tool_use" if j.get("tools") else "end_turn",
            "usage": {"inputTokens": 0, "outputTokens": 0}}
    tmp = res.with_suffix(".tmp")
    tmp.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    tmp.replace(res)
    print(f"답함 {res.name}")


if __name__ == "__main__":
    folder, cmd = Path(sys.argv[1]), sys.argv[2]
    if cmd == "next":
        show(folder, float(sys.argv[3]) if len(sys.argv) > 3 else 60)
    elif cmd == "answer":
        answer(folder, sys.argv[3], sys.argv[4])
    else:
        sys.exit("next | answer")
