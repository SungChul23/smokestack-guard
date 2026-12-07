"""거르기 칸의 지역 값 확인(clean_filters): 실제 지역·사업장 이름이 아니면 버린다(12-05 측정: 모델이 'exclude_gyeonggi'를 지어냄).

(12-05: 질문 낱말을 정규식으로 찾아 모델에게 다시 고르게 하던 '칸 덮기'는 없앴다. 질문의 뜻은 모델이 읽고, 코드는 형식만 본다.)
"""

from __future__ import annotations

import re
import time
from typing import Any

from app.tools.core import REGION_ALIASES

_SUFFIX = re.compile(r"(특별자치도|특별자치시|특별시|광역시|도|시|군|구)$")

_cache: dict[str, Any] = {"at": 0.0, "regions": {}, "sites": []}


def _vocab(db: Any) -> tuple[dict[str, str], list[str]]:
    """(지역 낱말 → 정식 이름, 사업장 이름 목록). 10분 캐시. DB를 못 읽으면 빈 사전(검사를 건너뛴다)."""
    if time.monotonic() - _cache["at"] < 600 and _cache["regions"]:
        return _cache["regions"], _cache["sites"]
    regions: dict[str, str] = {}
    sites: list[str] = []
    try:
        for r in db.query("SELECT DISTINCT region_sido, region_sigungu FROM ref.site"):
            for full in (r.get("region_sido"), r.get("region_sigungu")):
                if not full:
                    continue
                regions[full] = full
                base = _SUFFIX.sub("", full)
                if len(base) >= 2:
                    regions.setdefault(base, full)
        for short, full in REGION_ALIASES.items():
            regions.setdefault(short, full)
        sites = [str(r["display_name"]) for r in db.query("SELECT display_name FROM ref.site")]
    except Exception:  # noqa: BLE001 검사는 덤이다
        return {}, []
    _cache.update(at=time.monotonic(), regions=regions, sites=sites)
    return regions, sites


def clean_filters(calls: list[dict[str, Any]], db: Any) -> list[dict[str, Any]]:
    """거르기 칸의 지역 값이 실제 지역·사업장 이름의 일부가 아니면 버린다(지어낸 값)."""
    regions, sites = _vocab(db)
    if not regions:
        return calls
    out = []
    for c in calls:
        a = dict(c.get("args") or {})
        f = a.get("filter")
        if isinstance(f, dict):
            f = dict(f)
            for k in ("region", "region_not"):
                v = str(f.get(k) or "").replace(" ", "")
                if v and not any(v in r.replace(" ", "") or r.replace(" ", "") in v for r in regions) and not any(v in s.replace(" ", "") for s in sites):
                    f.pop(k)
            a["filter"] = f
        out.append({**c, "args": a})
    return out
