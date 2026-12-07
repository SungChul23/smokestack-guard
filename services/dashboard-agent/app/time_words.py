"""기간 말 → 칸(12-06): 질문 속 기간 표현만 읽어 '이 말은 이 칸'을 사실 한 줄로 모델에게 보인다(정하지는 않는다).

Haiku는 '최근 5일·4일동안·일주일동안'을 정해진 기간 값 중 가까운 것(최근 3일)으로 뭉개거나 날짜를 하루 틀리게 셌다(12-06 고정 31문항).
뜻을 정하는 정규식이 아니라 기간 표현의 해석기다: 숫자·단위가 분명한 말만 읽고, 모르면 아무 줄도 내지 않는다.
"""

from __future__ import annotations

import re

_N = r"(\d{1,2}|한|두|세|네|다섯|여섯|일곱)"
_KO = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7}
RULES: list[tuple[str, str]] = [  # (표현, 칸) — 먼저 맞는 것 하나
    (r"(?:최근|지난)\s*" + _N + r"\s*일(?:\s*(?:동안|간|치))?|" + _N + r"\s*일\s*(?:동안|간|치)", "days"),
    (r"일주일|1\s*주일|한\s*주(?:일)?(?:\s*동안)?|지난\s*7\s*일|7\s*일\s*(?:동안|간)", "period=week"),
    (r"지난\s*달|지난달|전월", "period=last_month"),
    (r"이번\s*달|이달|당월", "period=month"),
    (r"어제", "period=yesterday"),
    (r"오늘|하루\s*동안|금일", "period=today"),
    (r"지금|현재|실시간", "period=latest"),
]


def _num(t: str) -> int | None:
    return int(t) if t.isdigit() else _KO.get(t)


def time_hint(question: str) -> str:
    """'[기간 말] '최근 5일동안' → days=5' 같은 한 줄. 기간 말이 없으면 빈 글."""
    q = str(question or "")
    for rx, field in RULES:
        m = re.search(rx, q)
        if not m:
            continue
        if field == "days":
            n = _num(next(g for g in m.groups() if g))
            if not n or n > 31:
                return ""
            if n == 1:
                return f"[기간 말] '{m.group(0).strip()}' → period=today"
            return f"[기간 말] '{m.group(0).strip()}' → days={n}" + (" (period=week와 같다)" if n == 7 else "")
        return f"[기간 말] '{m.group(0).strip()}' → {field}"
    return ""
