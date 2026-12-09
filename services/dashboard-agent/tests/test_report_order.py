"""리포트 굴뚝 순서(12-09 결정, app/tools/report.py order_rows·shown_rows).

굴뚝 많은 사업장(포스코) 리포트가 미수신 굴뚝만 보여 주던 것: 초과 다음이 '값 없는 시간' 순이었다.
→ 초과 칸 많은 순 → 기간 최고 기준 대비 % 순. 정상 값이 하나도 없는 굴뚝은 한 줄로 묶고, 대표는 가장 덜 빈 곳(수신 기록이 많은 곳).
"""

from __future__ import annotations

from app.tools.report import order_rows, shown_rows


def row(name: str, *, exceed: int = 0, mx: float | None = None, n_ok: int = 48, n_rows: int = 48) -> dict:
    return {"subject": name, "stack_key": name, "nox_exceed": exceed, "nox_max": mx, "nox_limit": 100.0, "nox_n_ok": n_ok, "nox_n_rows": n_rows,
            "sox_exceed": 0, "sox_max": None, "sox_limit": None, "sox_n_ok": 0, "sox_n_rows": 0}


def test_exceed_then_highest_ratio_and_empty_stacks_last():
    rows = [row("미수신A", n_ok=0, n_rows=0), row("근접", mx=95.0), row("초과", exceed=2, mx=120.0), row("가동중지B", n_ok=0, n_rows=40), row("낮음", mx=20.0)]
    assert [r["subject"] for r in order_rows(rows)] == ["초과", "근접", "낮음", "가동중지B", "미수신A"]


def test_empty_stacks_become_one_line_led_by_the_least_empty():
    shown, limited = shown_rows([row("미수신A", n_ok=0, n_rows=0), row("근접", mx=95.0), row("가동중지B", n_ok=0, n_rows=40)], 40)
    assert not limited and [r["subject"] for r in shown] == ["근접", "값 없는 굴뚝 2곳(대표 가동중지B)"]
    assert shown[-1]["no_data"] == 2 and shown[-1]["no_data_members"] == ["가동중지B", "미수신A"]


def test_many_stacks_keep_the_grouped_line_within_the_limit():
    rows = [row(f"굴뚝{i:02d}", mx=float(i)) for i in range(60)] + [row(f"빈{i}", n_ok=0, n_rows=i) for i in range(30)]
    shown, limited = shown_rows(rows, 40)
    assert limited and len(shown) == 40
    assert shown[0]["subject"] == "굴뚝59" and shown[38]["subject"] == "굴뚝21"  # 기준 대비 높은 순 39곳
    assert shown[-1]["subject"] == "값 없는 굴뚝 30곳(대표 빈29)"  # 미수신이 40곳을 채우지 않는다
