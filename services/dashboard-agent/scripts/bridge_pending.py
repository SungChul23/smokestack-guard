"""로컬 다리에서 답을 기다리는 요청을 짧게 보여 준다(시스템 프롬프트·도구 목록은 길어서 이름만).

사용: python scripts/bridge_pending.py <다리 폴더>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(d: str) -> None:
    root = Path(d)
    found = False
    for req in sorted(root.glob("req_*.json")):
        res = root / req.name.replace("req_", "res_")
        if res.exists():
            continue
        found = True
        r = json.loads(req.read_text(encoding="utf-8"))
        tools = [t["toolSpec"]["name"] for t in (r.get("toolConfig") or {}).get("tools", []) if "toolSpec" in t]
        print(f"=== {req.name}  (도구 {len(tools)}개: {', '.join(tools)})")
        for m in r.get("messages", [])[-6:]:
            for c in m["content"]:
                if "text" in c:
                    print(f"[{m['role']}] {c['text']}")
                elif "toolUse" in c:
                    print(f"[{m['role']}] 도구 호출 {c['toolUse']['name']} {json.dumps(c['toolUse']['input'], ensure_ascii=False)} (id {c['toolUse']['toolUseId']})")
                elif "toolResult" in c:
                    print(f"[{m['role']}] 도구 결과(id {c['toolResult']['toolUseId']}) {json.dumps(c['toolResult']['content'], ensure_ascii=False)[:1500]}")
    if not found:
        print("(기다리는 요청 없음)")


if __name__ == "__main__":
    main(sys.argv[1])
