'''
- 검수 결과(review.csv의 행들) -> 크기 구간별 ok/maybe/fail 개수와 ok 비율
- 전체 ok 비율만 보면 작은 연기의 실패가 큰 연기의 성공에 가려지므로 구간별로 따로 셈
'''
from src.bins import BIN_NAMES

VERDICTS = ("ok", "maybe", "fail")

def summarize(rows):
    '''
        rows: verdict, bin 열이 있는 dict 목록
        반환: {구간 이름: {"n", "ok", "maybe", "fail", "ok_ratio"}}, 마지막에 "all"(전체)
        빈 구간의 ok_ratio는 None
    '''
    out = {name: {"n": 0, "ok": 0, "maybe": 0, "fail": 0} for name in (*BIN_NAMES, "all")}
    for r in rows:
        v = r["verdict"].strip()
        if v not in VERDICTS:                                   # 빈 칸·오타는 집계 전에 멈춤
            raise ValueError(f"verdict는 {VERDICTS} 중 하나여야 함: {r['verdict']!r}")
        for name in (r["bin"], "all"):                          # 자기 구간과 전체에 한 번씩 셈
            out[name]["n"] += 1
            out[name][v] += 1
    for s in out.values():
        s["ok_ratio"] = s["ok"] / s["n"] if s["n"] else None    # 0으로 나누지 않음
    return out