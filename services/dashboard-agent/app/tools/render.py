"""도구 결과(ToolResult) → 사람이 읽는 문장. 숫자는 결과 값을 그대로 쓴다(모델이 다시 쓰지 않는다).
답 모양(2026-12-05): 제목 한 줄 + 답 한 문장(합쇼체 끝맺음은 한 번) + 근거는 괄호 + 기준 시각 한 줄(끝맺음 없이). '보여 드립니다'·'N곳입니다' 같은 군말은 쓰지 않는다."""

from __future__ import annotations

import math
from datetime import datetime

from app.tools.core import ToolResult, is_exceed, unit_of_label

_WORD = {"mean": "평균", "max": "최댓값", "min": "최솟값", "median": "중앙값", "stddev": "표준편차"}


def _n(v: float | None, digits: int = 2) -> str:
    return "-" if v is None else f"{v:,.{digits}f}"


def _t(v: datetime | None) -> str:
    return "-" if v is None else v.strftime("%Y-%m-%d %H:%M")


def _sites(s: dict) -> str:
    """굴뚝 수 뒤에 붙는 사업장 수(12-07: 화면 카드는 사업장 단위로 세어 숫자가 달라 보였다)."""
    return f"(사업장 {s['n_sites']}곳)" if s.get("n_sites") else ""


def _u(r: ToolResult) -> str:
    return unit_of_label(r.meta.item)


def _rank_head(r: ToolResult) -> str:
    """순위 결과 한 줄(2026-12-04, 표만 나오면 딱딱하다는 의견): '1위는 ○○ 굴뚝 3, 최댓값 45.20 ppm(허용기준의 96.0%)입니다.'"""
    top = r.rows[0]
    if top.get("score") is None:
        return ""
    s = r.summary
    word = {"max": "최댓값", "mean": "평균", "min": "최솟값", "last": "지금 값"}.get(s.get("measure"), "값")
    if s.get("unit") == "%":
        ppm = f"({_n(top['ppm'])} {_u(r)})" if top.get("ppm") is not None else ""
        return f"1위는 {top['subject']}{_ro(top['subject'])} 기준 대비 {word} {_n(top['score'], 1)}%{ppm}입니다."
    pct = f"(허용기준의 {_n(100 * top['score'] / top['limit_value'], 1)}%)" if top.get("limit_value") else ""
    return f"1위는 {top['subject']}{_ro(top['subject'])} {word} {_n(top['score'])} {_u(r)}{pct}입니다."


def _trend_head(r: ToolResult) -> str:
    """추이 결과 한 줄: 가장 높았던 때와 마지막 값."""
    pts = [p for p in r.rows if p.get("value") is not None]
    if not pts:
        return ""
    avg = r.summary.get("grain") not in (None, "slot")
    hi = max(pts, key=lambda p: p["value"])
    ratio = f"(기준의 {_n(hi['ratio_pct'], 1)}%)" if hi.get("ratio_pct") is not None and not avg else ""
    last = pts[-1]
    return (f"{'평균이 ' if avg else ''}가장 높았던 때는 {_t(hi['t'])}의 {_n(hi['value'])} {_u(r)}{ratio}, "
            f"마지막은 {_t(last['t'])}의 {_n(last['value'])} {_u(r)}입니다.")


def _footer(r: ToolResult) -> str:
    if not r.meta.as_of:
        return ""
    if r.tool in ("decision_status", "forecast"):  # AI 판정은 최신 측정보다 늦을 수 있어 '측정분'과 구분한다(spec 324)
        return f"{_t(r.meta.as_of)} 판정 기준(측정값 조회와 시각이 다를 수 있음)"
    if r.tool not in ("month_card", "complaint") and r.meta.end is not None and r.meta.end <= r.meta.as_of:  # 끝난 기간(리포트·민원 자료는 기준 시각을 늘 적는다, spec 322 FR-3)(어제·날짜·지난주·지난달): 본문에 기간이 있고, 오늘 시각이 붙으면 '어제 값인데 오늘?'으로 읽힌다(12-07 운영)
        return ""
    return f"{_t(r.meta.as_of)} 측정분 기준"


def _at(r: ToolResult, at: datetime | None) -> str:
    """' (… 측정)': 값의 측정 시각. 끝의 기준 시각 줄과 같으면 쓰지 않는다(같은 시각을 두 번 적지 않는다)."""
    return "" if at is None or at == r.meta.as_of else f" ({_t(at)} 측정)"


def _counts(s: dict) -> str:
    return f"(사용 {s.get('n_used', 0)}건 · 상태 제외 {s.get('n_excluded', 0)}건 · 행 없음 {s.get('n_missing', 0)}건)"


def _standard(s: dict, r: ToolResult) -> str:
    """'으로 기준 50.00 ppm의 92.0%(기준 이내)' — 값 뒤에 붙는 구절(문장을 따로 만들지 않는다)."""
    ratio, limit = s.get("ratio_pct"), s.get("limit_value")
    if ratio is None or limit is None:
        return ""
    return f"으로 기준 {_n(limit)} {_u(r)}의 {_n(ratio, 1)}%({'기준 초과' if s.get('over', is_exceed(ratio)) else '기준 이내'})"


def _value_lines(r: ToolResult) -> list[str]:
    s, item, period = r.summary, r.meta.item or "", r.meta.period_label or ""
    measure = s.get("measure")
    if r.status == "empty":
        why = ", ".join(f"{x['reason']} {x['n']}칸" for x in s.get("excluded_reasons", []))
        from app.tools.catalog import josa

        what = "값" if measure in (None, "last") else {**_WORD, "ratio": "기준 대비 비율", "peak_time": "가장 높았던 시각"}.get(measure, "값")  # 물은 값을 말한다(12-07 감중)
        return [f"{item}의 {period}{josa(period, '은는')} 정상 숫자 관측이 없어 {what}{josa(what, '을를')} 계산하지 못했습니다." + (f" (상태: {why})" if why else "")]  # '하루는'(12-05)
    if measure == "last":
        return [f"{item}의 가장 최근 정상 값은 {_n(s['value'])} {_u(r)}{_standard(s, r)}입니다.{_at(r, s.get('at'))}"]
    if measure == "ratio":
        return [f"{item}의 {period} 허용기준 대비 최대 {_n(s['max_ratio_pct'], 1)}%, 평균 {_n(s['mean_ratio_pct'], 1)}%입니다. {_counts(s)}"]
    if measure == "peak_time":
        same = f", 같은 값 {s['n_same']}칸 중 가장 이른 시각" if (s.get("n_same") or 1) > 1 else ""
        return [f"{item}의 {period} 가장 높은 값은 {_t(s.get('at'))}의 {_n(s['value'])} {_u(r)}{_standard(s, r)}입니다. ({_counts(s)[1:-1]}{same})"]
    return [f"{item}의 {period} {_WORD.get(measure, '')}은 {_n(s['value'])} {_u(r)}{_standard(s, r)}입니다. {_counts(s)}"]


def _fr(v: float | None) -> str:
    """수신률 표시: 소수 1자리 내림(99.96 → 99.9). 반올림하면 기준 경계에서 실제보다 좋게 보인다."""
    return "-" if v is None else f"{math.floor(v * 10 + 1e-9) / 10:,.1f}"


def _fp(v: float | None) -> str:
    """기준 대비 표시: 정수 내림(99.6 → 99). 반올림하면 99.6%가 '100%'로 보여 초과로 오해된다."""
    return "-" if v is None else f"{math.floor(v + 1e-9):,d}"


def _ro(word: str) -> str:
    """'으로/로' 조사. 받침이 있으면(ㄹ 받침 제외) '으로'. 숫자는 읽는 소리로 본다(0·3·6은 '으로')."""
    last = word.rstrip()[-1:] if word.strip() else ""
    if last.isdigit():
        return "으로" if last in "036" else "로"
    if "가" <= last <= "힣":
        jong = (ord(last) - 0xAC00) % 28
        return "으로" if jong and jong != 8 else "로"
    return "로"


def _dur(minutes: int | None) -> str:
    """분 → '24시간', '2시간 30분', '30분'."""
    if not minutes:
        return "0분"
    h, m = divmod(int(minutes), 60)
    return " ".join(x for x in (f"{h}시간" if h else "", f"{m}분" if m else "") if x)


_NAMES = {"nox": "NOx", "sox": "SOx"}


def other_items_line(other: dict) -> str:
    from app.tools.report import (
        other_items_line as line,  # 리포트 모듈이 render를 쓰지 않아도 순환을 피한다
    )

    return line(other)


def _report_items(r: ToolResult) -> tuple[dict[str, str], dict[str, str]]:
    """리포트에 표시한 물질의 (이름, 단위)(12-09: 7종 중 고른 2종). 예전 결과(칸 없음)는 NOx·SOx·ppm."""
    its = r.summary.get("items") or [{"id": k, "label": v, "unit": "ppm"} for k, v in _NAMES.items()]
    return {x["id"]: x["label"] for x in its}, {x["id"]: x.get("unit") or "ppm" for x in its}


def _peak_line(name: str, p: dict, single: bool, unit: str = "ppm") -> str:
    if p["value"] is None:
        return f"{name}는 정상 값이 없어 최고값을 계산하지 못했습니다."
    where = "" if single else f" {p['subject']}에서"
    same = f" 같은 값이 {p['n_same']}칸이라 가장 이른 시각을 적었습니다." if (p.get("n_same") or 1) > 1 else ""
    return f"{name} 최고값은 {_n(p['value'])} {unit}이고{where} {_t(p['at'])}에 나왔습니다.{same}"


def _change_line(ch: dict, names: dict[str, str] = _NAMES, units: dict[str, str] | None = None) -> str:
    parts = []
    for i, name in names.items():
        c = ch["items"][i]
        u = (units or {}).get(i, "ppm")
        if c["n_ok_prev"] == 0:
            parts.append(f"{name}는 비교할 자료가 없습니다")
        else:
            parts.append(f"{name} 수신률 {_fr(c.get('rate_prev_raw', c['rate_prev']))}%→{_fr(c.get('rate_now_raw', c['rate_now']))}%, 최고값 {_n(c['max_prev'])}→{_n(c['max_now'])} {u}, 초과 칸 {c['exceed_prev']}→{c['exceed_now']}")
    return f"직전 기간({ch['prior_label']})과 비교하면 " + "; ".join(parts) + "."


def _some_or_none(prefix: str, present: list[str], absent: list[str]) -> str:
    """'…은 NOx 2칸이고 SOx는 없습니다' / '…은 없습니다' / '…은 NOx 2칸, SOx 1칸입니다'."""
    if not present:
        return f"{prefix} 없습니다."
    tail = f"이고 {'·'.join(absent)}는 없습니다." if absent else "입니다."
    return f"{prefix} {', '.join(present)}{tail}"


def _report_lines(r: ToolResult) -> list[str]:
    """운영 요약 리포트의 문장(spec 322 섹션 1~6). 숫자는 결과 값을 그대로 쓰고, 값이 없으면 '-'로 둔다.
    굴뚝 하나(single)일 때는 '몇 곳'·'가장 많은 곳' 같은 여러 굴뚝용 말을 쓰지 않는다."""
    sec = r.summary["sections"]
    ov, rc, pk, ex, gp, ch = sec["overview"], sec["reception"], sec["peaks"], sec["exceed"], sec["gaps_top"], sec["change"]
    names, units = _report_items(r)
    other = other_items_line(sec.get("other_items") or {})
    prog = " (진행 중)" if ov["in_progress"] else ""
    head = f"대상 {ov['target']} · 기간 {r.meta.period_label}{prog} · 자료 기준 {_t(r.meta.as_of)}."
    if ov.get("single"):
        exp = ov["expected_slots"]
        rate = ", ".join(f"{n} {_fr(rc.get('rate_raw', rc['rate'])[i])}%({ov['used_slots'][i]}/{exp}칸)" for i, n in names.items())
        row = r.rows[0] if r.rows else {}
        out = [head, f"정상 수신률은 {rate}입니다."]
        out += [_peak_line(n, pk[i], True, units[i]) for i, n in names.items()]
        out.append(_some_or_none("허용기준 100% 이상인 30분 칸은", [f"{n} {ex[i]['slots']}칸({_n(ex[i]['hours'], 1)}시간)" for i, n in names.items() if ex[i]["slots"]],
                                 [n for i, n in names.items() if not ex[i]["slots"]]))
        out.append(_some_or_none("값이 비어 있던 시간은", [f"{n} {_dur(row.get(f'{i}_gap_min'))}" for i, n in names.items() if row.get(f"{i}_gap_min")],
                                 [n for i, n in names.items() if not row.get(f"{i}_gap_min")]))
        out.append(_change_line(ch, names, units))
        return [*out, other] if other else out
    shown = f" 중 {ov['n_listed']}곳을 표에 보여 드립니다" if ov["n_listed"] < ov["n_stacks"] else ""
    used = ", ".join(f"{n} {ov['used_slots'][i]}칸" for i, n in names.items())
    out = [f"{head} 굴뚝 {ov['n_stacks']}곳{shown}입니다. 집계에 쓴 정상 수신 칸은 {used}입니다."]
    rate = ", ".join(f"{n} {_fr(rc.get('rate_raw', rc['rate'])[i])}%" for i, n in names.items())
    out.append(f"정상 수신률은 {rate}이고, 정상 값이 한 번도 없던 굴뚝은 {rc['n_no_valid']}곳입니다.")
    out += [_peak_line(n, pk[i], False, units[i]) for i, n in names.items()]
    for i, n in names.items():
        e = ex[i]
        if not e["slots"]:
            out.append(f"허용기준 100% 이상인 {n} 30분 칸은 없습니다.")
            continue
        top = f" 가장 많은 곳은 {e['top'][0][1]}({e['top'][0][0]}칸)입니다." if e["top"] and e["stacks"] > 1 else ""
        out.append(f"허용기준 100% 이상인 {n} 30분 칸은 {e['slots']}칸({_n(e['hours'], 1)}시간), 해당 굴뚝 {e['stacks']}곳입니다.{top}")
    if gp:
        out.append(f"값이 비어 있는 시간이 가장 긴 굴뚝은 {gp[0]['subject']}{_ro(gp[0]['subject'])} {_dur(gp[0]['minutes'])}입니다.")
    out.append(_change_line(ch, names, units))
    return [*out, other] if other else out


def _names(items: list[str], total: int, limit: int = 3) -> str:
    """이름 앞 limit개 + '외 N곳'. N은 목록 길이가 아니라 전체 수(total) 기준이다: 목록은 상위 몇 곳만 실려 온다."""
    shown = items[:limit]
    rest = total - len(shown)
    return ", ".join(shown) + (f" 외 {rest}곳" if rest > 0 else "")


def _pdf_pages(n: int) -> str:
    """PDF 분량(pdf-layout-rules.md): 굴뚝 1~3개 1장, 4~10개 2장, 그보다 많으면 본문 2장 + 부록."""
    return "1장" if n <= 3 else ("2장" if n <= 10 else "본문 2장 + 부록")


def _report_short(r: ToolResult) -> list[str]:
    """내려받기 전 요약(결정 2026-12-01): 결론 1줄 + 확인 3줄 + 받을 내용. 나머지는 '자세히 보기'(render_details)로 접는다.
    결론 줄에 초과·무수신 대상 이름을 넣는다: 직전 대화로 모델에 넘어가는 앞 300자 안에 들어가야 후속 질문이 이어진다."""
    sec = r.summary["sections"]
    ov, rc, pk, ex, gp, ch = sec["overview"], sec["reception"], sec["peaks"], sec["exceed"], sec["gaps_top"], sec["change"]
    when = f"{r.meta.period_label}{' (진행 중)' if ov['in_progress'] else ''}"
    names, units = _report_items(r)
    other = other_items_line(sec.get("other_items") or {})

    def peak(i: str, with_subject: bool) -> str:
        p = pk[i]
        if p["value"] is None:
            return f"{names[i]} 값 없음"
        where = f"{p['subject']}, " if with_subject else ""
        same = f", 같은 값 {p['n_same']}칸" if (p.get("n_same") or 1) > 1 else ""
        return f"{names[i]} {_n(p['value'])} {units[i]}({where}{_t(p['at'])}{same})"

    def prev_rate() -> str:
        if all(ch["items"][i]["n_ok_prev"] == 0 for i in names):
            return f"직전 기간({ch['prior_label']}) 자료 없음"
        return f"직전 기간({ch['prior_label']}) " + " / ".join(f"{_fr(ch['items'][i].get('rate_prev_raw', ch['items'][i]['rate_prev']))}%" if ch["items"][i]["n_ok_prev"] else "자료 없음" for i in names)

    if ov.get("single"):
        exc = [f"{names[i]} {ex[i]['slots']}칸({_n(ex[i]['hours'], 1)}시간)" for i in names if ex[i]["slots"]]
        row = r.rows[0] if r.rows else {}
        gaps = [f"{names[i]} {_dur(row.get(f'{i}_gap_min'))}" for i in names if row.get(f"{i}_gap_min")]
        head = f"{when} {ov['target']}: " + (f"기준 초과 {', '.join(exc)}" if exc else "기준 초과 없음") + f", 최고 {peak(next(iter(names)), False)}."
        checks = [
            "· 수신률 " + " / ".join(f"{names[i]} {_fr(rc.get('rate_raw', rc['rate'])[i])}%({ov['used_slots'][i]}/{ov['expected_slots']}칸)" for i in names) + f" · {prev_rate()}",
            "· 최고값 " + " / ".join(peak(i, False) for i in names),
            "· 값이 빈 시간 " + (", ".join(gaps) if gaps else "없음"),
        ]
        n_rows = 1
    else:
        top = [x["subject"] for x in ov.get("exceed_top", [])]
        n_exc = ov.get("n_exceed_stacks", 0)
        exc_part = f"기준 초과 {n_exc}곳({_names(top, n_exc)})" if n_exc else "기준 초과 없음"
        none_part = f", 정상 값이 없던 곳 {rc['n_no_valid']}곳({_names(rc['no_valid'], rc['n_no_valid'])})" if rc["n_no_valid"] else ""
        head = f"{when} {ov['target']} 굴뚝 {ov['n_stacks']}곳: {exc_part}{none_part}."
        checks = [
            "· 수신률 " + " / ".join(f"{names[i]} {_fr(rc.get('rate_raw', rc['rate'])[i])}%" for i in names) + f" · {prev_rate()}",
            "· 최고값 " + " / ".join(peak(i, True) for i in names),
            "· 값이 가장 오래 빈 곳 " + (f"{gp[0]['subject']} {_dur(gp[0]['minutes'])}" if gp else "없음"),
        ]
        n_rows = int(r.summary.get("n_rows_full") or len(r.rows))
    grouped = int((r.rows[-1].get("no_data") or 0) if r.rows else 0)  # 12-09: 값 없는 굴뚝은 표에서 한 줄
    cut = (f"(표에는 초과·기준 대비 최고 순 {len(r.rows)}줄)" if r.summary.get("limited")
           else f"(표에는 값 없는 굴뚝 {grouped}곳을 한 줄로)" if grouped > 1 else "")
    receive = (f"받을 내용: CSV 굴뚝 {n_rows}곳 × {len(r.summary.get('csv_columns') or r.columns)}열{cut} · PDF {_pdf_pages(n_rows)} · "
               "기준 허용기준 100% · 자료 약 70분 지연 · 참고용(법적 효력 없음) — 자세한 섹션은 '자세히 보기'")
    return [head, *checks, *([other] if other else []), receive]


def _pct(v: float | None) -> str:
    return "없음" if v is None else f"{v:.0f}%"


def _decision_lines(r: ToolResult) -> list[str]:
    s = r.summary
    out: list[str] = []
    if s.get("view") == "cause":
        groups: dict[tuple, list[dict]] = {}
        for x in r.rows:
            groups.setdefault((x["stack"], x["item"], x["stage"], x["rule"]), []).append(x)
        for (stack, item, _stage, rule), xs in list(groups.items())[:6]:
            out.append(f"{stack} · {item} 판정 {xs[0].get('stage_label') or _stage}: {rule}(규칙).")
            got = [x for x in xs if x["n"] is not None and x.get("kind", "진입 점수 근거") == "진입 점수 근거"]  # 12-08 E 05: 분류 근거와 회귀 근거를 섞지 않는다
            reg = [x for x in xs if x["n"] is not None and x.get("kind") == "60분 뒤 예측 비율 근거"]
            out.append("진입 점수 근거 후보: " + " ".join(f"{'①②③'[i]} {x['basis']}" for i, x in enumerate(got[:3])) if got else "(모델 설명 없음, 규칙 판정 이유만)")
            if reg:
                out.append("60분 뒤 예측 비율 근거 후보: " + " ".join(f"{'①②③'[i]} {x['basis']}" for i, x in enumerate(reg[:3])))
        return out
    for x in r.rows[:8]:
        pred = f" · 60분 뒤 예측 {_pct(x['pred_pct'])}(모델)" if "pred_pct" in x else ""
        # 12-08 E 요청 01: 판정보다 새 실측이 있으면 판정 때 비율을 '지금'이라 하지 않고 최신 실측을 함께 말한다
        newer = str(x.get("freshness", "")).startswith("이전 예측") and x.get("obs_at")
        now_obs = (f" · 최신 실측 {x['obs_at']:%H:%M} " + (_pct(x["obs_ratio_pct"]) if x.get("obs_ratio_pct") is not None else str(x.get("obs_state")))) if newer else ""
        when = "판정 때" if newer else "지금"
        score = x.get("score") or f"{_pct(x['prob_pct'])}"
        if x.get("rule_id") == "model_entry":  # 판정 규칙 v2(12-07): 모델이 단계를 정한 경고는 실측 경고와 나눠 말하고 지금 %를 앞에 둔다
            out.append(f"{x['stack']} · {x['item']}: AI 사전 예측 — {when} {_pct(x['ratio_pct'])}(실측)이지만 모델이 60분 안 기준 90% 진입을 예측했습니다"
                       f"(진입 점수 {score}, 모델 참고){pred}{now_obs}")
            continue
        out.append(f"{x['stack']} · {x['item']}: {x.get('stage_label') or x['stage']} — {x['rule']}. {when} 비율 {_pct(x['ratio_pct'])}(실측) · 60분 안 진입 점수 {score}(모델 참고){pred}{now_obs}")
    if len(r.rows) > 8:
        out.append(f"(나머지 {len(r.rows) - 8}건은 표에)")
    models = ", ".join(s.get("model_ids") or []) or "없음"
    out.append(f"규칙 {s.get('rules_version') or '-'} · 모델 {models}")
    return out


_EMPTY_WHY = (("n_stopped", "가동중지"), ("n_no_signal", "미수신"), ("n_maintenance", "보수중"), ("n_inspection", "점검중"), ("n_checking", "확인중"),
              ("n_not_monitored", "미측정"), ("n_other", "확인 불가·기타"), ("n_null_value", "값 없음"), ("n_no_row", "수신 기록 없음"))


def _empty_why(x: dict) -> str:
    return "·".join(f"{k} {x[f]}" for f, k in _EMPTY_WHY if x.get(f))


_EMPTY_LABEL = {"stopped": "가동중지", "no_signal": "미수신", "no_row": "수신 기록 없음"}


def _empty_lines(r: ToolResult) -> list[str]:
    """빈 칸 현황(12-06): 몇 칸·어떤 이유·끝까지 이어진 빈 구간이 언제부터·마지막 정상. 모두 조회 결과의 사실."""
    s = r.summary
    if r.status != "ok":
        return []
    if s.get("one_stack"):
        x = r.rows[0] if r.rows else None
        if not x:
            return [f"이 기간 {s['expected_slots']}칸에 빈 칸이 없습니다."]
        since = f" {_t(x['empty_since'])}부터 {x['empty_reason']} 상태가 기간 끝까지 이어집니다." if x.get("empty_since") else ""
        last = f" 마지막 정상 값은 {_t(x['last_ok'])}입니다." if x.get("last_ok") else " 정상 값을 받은 기록이 없습니다."
        runs = s.get("runs") or []
        run_txt = (" 빈 구간: " + ", ".join(f"{_t(g['from'])}부터 {_dur(g['minutes'])} {g['reason']}" for g in runs[:3]) + (f" 외 {len(runs) - 3}개" if len(runs) > 3 else "") + ".") if runs else ""
        return [f"{s['expected_slots']}칸 중 {x['n_empty']}칸이 비었습니다({_empty_why(x)}).{since}{last}{run_txt}"]
    if s["focus"] == "breaks":  # 끊김(12-07 결정): 끊김 잦은 순 + 기간 내내 값 없음 + 빈 칸 많은 곳
        when = r.meta.period_label or "이 기간"
        out = []
        if r.rows:
            top = r.rows[0]
            out.append(f"{when} 값이 들어오다 끊긴 횟수가 가장 많은 곳은 {top['subject']} {top['n_breaks']}번(빈 칸 {top['n_empty']}칸)입니다. "
                       f"(끊김이 있던 굴뚝 {s['n_matched']}곳 · 끊김 = 정상 값 다음 칸이 빈 칸, 표 {len(r.rows)}곳)")
        else:
            out.append(f"{when} 값이 들어오다 끊긴 굴뚝은 없습니다.")
        if s.get("n_never"):
            more = f" 외 {s['n_never'] - len(s['never'])}곳" if s["n_never"] > len(s["never"]) else ""
            out.append(f"기간 내내 값이 하나도 없던 굴뚝은 {s['n_never']}곳입니다: {', '.join(s['never'])}{more}.")
        if s.get("most_empty"):
            out.append("빈 칸이 가장 많은 곳(값이 있던 굴뚝 중): " + " · ".join(
                f"{x['subject']} {x['n_empty']}칸" + (f"({', '.join(f'{_EMPTY_LABEL[k]} {v}' for k, v in x['why'].items())})" if x["why"] else "") for x in s["most_empty"]) + ".")
        return out
    what = "빈 칸" if s["focus"] == "empty" else s["focus_label"]
    if not r.rows:
        return [f"굴뚝 {s['n_stacks']}곳 중 {what}이 있는 곳은 없습니다. (굴뚝마다 {s['expected_slots']}칸)"]
    top = r.rows[0]
    since = f"이고, {_t(top['empty_since'])}부터 {top['empty_reason']} 상태가 기간 끝까지 이어집니다" if top.get("empty_since") else "입니다"
    lead = f"{top['subject']} {top['n_empty']}칸" if s["focus"] == "empty" else f"{top['subject']} {what} {top['n_' + s['focus']]}칸"
    total = " · ".join(f"{k} {s['by_reason'][f[2:]]}" for f, k in _EMPTY_WHY if s["by_reason"].get(f[2:]))
    pre = "" if s["focus"] == "empty" else f"빈 칸 모두 {top['n_empty']}칸: "
    return [f"굴뚝 {s['n_stacks']}곳 중 {s['n_matched']}곳에 {what}이 있습니다. 가장 많은 곳은 {lead}({pre}{_empty_why(top)}){since}.",
            f"(굴뚝마다 {s['expected_slots']}칸 · 이유별 합계 {total} · 표 {len(r.rows)}곳)"]


def _limit_lines(r: ToolResult) -> list[str]:
    """기준 대비 현황(12-06): 무엇을 봤는지(look)에 따라 한 문장. 모두 조회 결과의 사실."""
    s = r.summary
    if r.status != "ok":
        return []
    c = s["counts"]
    if s.get("grade"):  # 등급(12-07): '주의 등급(기준의 70~80%)인', '주의 이상 등급(기준의 70% 이상)인'
        word = f"{s['grade']}{' 이상' if s.get('or_above') else ''} 등급(기준의 {s['grade_range']})인"
    else:
        word = "기준을 넘은" if s["condition"] == "exceed" else (f"기준의 {int(s['threshold'])}% 이상인(초과 포함)" if s.get("at_least") else f"기준의 {int(s['threshold'])}% 이상 100% 미만인")
    if s.get("one_stack"):
        if not r.rows:
            return []
        x = r.rows[0]
        now = f"지금 기준 대비 {_n(x['latest_ratio_pct'], 1)}%({_t(x['latest_at'])})" if x["latest_ratio_pct"] is not None else "기간 안 정상 값이 없습니다"
        peak = f", 기간 최대 {_n(x['max_ratio_pct'], 1)}%({_t(x['max_at'])})" if x["max_ratio_pct"] is not None else ""
        ev = (f", 초과 {x['n_events']}번(넘은 칸 {x['n_exceed_slots']} · 가장 긴 초과 {_dur(x['longest_minutes'])})" if x["n_events"] else ", 기준을 넘은 칸은 없습니다")
        since = f" {_t(x['exceeding_since'])}부터 넘은 상태가 이어집니다." if x.get("exceeding_since") else ""
        return [f"{now}{peak}{ev}.{since}"]
    when = r.meta.period_label or "이 기간"
    basis = "가장 최근 정상 값" if s["basis"] == "latest" else "기간 중 최대"
    rep = f"(굴뚝 {s['n_stacks']}곳: 초과 {c['초과']} · 근접 {c['근접']} · 정상 {c['정상']} · 자료 없음 {c['자료 없음']}, {basis} 기준)"
    look = s["focus"]
    at = f"({r.meta.start:%H:%M} 측정분)" if r.meta.start else ""
    if not r.rows:
        none = {"now": f"지금{at} {word} 굴뚝은 없습니다.", "any": f"{when}에 {word} 굴뚝은 없습니다.", "count": f"{when}에 기준을 넘은 적이 있는 굴뚝은 없습니다.",
                "duration": f"{when}에 기준을 넘은 적이 있는 굴뚝은 없습니다.", "new": f"{when}에 새로 기준을 넘은 굴뚝은 없습니다."}[look]
        return [f"{none} {rep}"]
    x = s.get("top") or r.rows[0]  # 사업장별로 묶은 표면 맨 앞 굴뚝은 summary.top(12-07)
    if look == "now":
        since = f", {_t(x['exceeding_since'])}부터 넘은 상태가 이어집니다" if x.get("exceeding_since") else ""
        head = f"지금{at} {word} 굴뚝은 {s['n_matched']}곳{_sites(s)}입니다. 가장 높은 곳은 {x['subject']} {_n(x['latest_ratio_pct'], 1)}%({_t(x['latest_at'])}){since}."
    elif look == "any":
        head = f"{when}에 {word} 굴뚝은 {s['n_matched']}곳{_sites(s)}입니다. 가장 높았던 곳은 {x['subject']} {_n(x['max_ratio_pct'], 1)}%({_t(x['max_at'])})입니다."
    elif look == "count":
        head = f"{when}에 기준을 넘은 굴뚝은 {s['n_matched']}곳, 초과는 모두 {s['total_events']}번입니다. 가장 많은 곳은 {x['subject']} {x['n_events']}번(넘은 칸 {x['n_exceed_slots']})입니다."
    elif look == "duration":
        head = f"가장 오래 이어진 초과는 {x['subject']} {_dur(x['longest_minutes'])}({_t(x['longest_from'])} ~ {_t(x['longest_to'])})입니다. (기준을 넘은 굴뚝 {s['n_matched']}곳)"
    else:
        before = f"직전 {_n(x['before_ratio_pct'], 1)}%" if x["before_ratio_pct"] is not None else "직전 값 없음"
        head = f"{when}에 새로 기준을 넘은 굴뚝은 {s['n_matched']}곳입니다. 먼저 넘은 곳은 {x['subject']}({before} → {_t(x['first_exceed_at'])}에 넘음)입니다."
    if s.get("group_by") == "site":  # 표는 사업장별(12-07)
        head += f" 사업장으로는 {s['n_sites_matched']}곳이고, 표는 사업장마다 해당한 굴뚝 번호만 적었습니다."
    return [head, rep]


def render_details(r: ToolResult) -> list[str]:
    """'자세히 보기'로 접는 내용. 운영 요약 리포트만 있다(섹션 1~6 전체 문장 + 기준·지연·참고용 안내)."""
    if r.tool != "period_report" or r.status != "ok":
        return []
    return _report_lines(r) + [n for n in r.notices]


def _compose_lines(r: ToolResult) -> list[str]:
    """조립 조회 문장 한 줄: 무엇이 가장 높은지(또는 단계 목록·묶음 수). 값이 없으면 notices가 이유를 말한다."""
    s, rows = r.summary, r.rows
    if r.status != "ok" or not rows:
        return [n for n in r.notices]
    if s.get("by_item"):  # 물질을 나란히 놓은 흐름
        return [*(f"{x['item']}: " + (f"가장 높던 칸은 기준의 {_n(x['top_pct'], 1)}%, " + (f"초과가 든 구간은 {', '.join(x['over'])}입니다." if x["over"] else "기준을 넘은 칸은 없습니다.") if x["top_pct"] is not None else "흐름은 표에 있습니다.") for x in s["by_item"]), *r.notices]
    vcol = next((c for c in r.columns if c["key"] == "v"), None)
    heads = [c["label"] for c in r.columns if c["key"][:1] == "g" and c["key"][1:].isdigit()]  # 묶기 칸 g0·g1…(단계 칸 grade와 구분)
    cmp_ = s.get("compare")
    if cmp_ and cmp_.get("n_matched_a") is not None:  # 목록끼리 두 시점 비교(12-09): 개수 차이
        d = int(cmp_["n_matched_a"]) - int(cmp_["n_matched_b"] or 0)
        return [f"{cmp_['label_b']}에는 {cmp_['n_matched_b']}곳, 이번에는 {cmp_['n_matched_a']}곳입니다({'+' if d > 0 else ''}{d}곳).", *r.notices]
    if cmp_ and rows and rows[0].get("dv") is not None and vcol is not None:  # 묶음별 두 시점: 첫 줄의 이번·비교·차이
        x, u = rows[0], (vcol.get("unit") or "")
        where = " · ".join(str(x[f"g{i}"]) for i in range(len(heads)))
        return [f"{where}: 이번 {_n(x['v'], 1)}{u}, {cmp_['label_b']} {_n(x['v_b'], 1)}{u}(차이 {'+' if x['dv'] > 0 else ''}{_n(x['dv'], 1)}{u}). 묶음 {len(rows)}개는 표에 있습니다.", *r.notices]
    if "n_matched" in s:  # 단계 목록
        x = rows[0]
        return [f"모두 {s['n_matched']}곳입니다. 가장 높은 곳은 {x['who']}({x['item']} {_n(x['v'], 1)}%, {x['grade']})입니다.", *r.notices]
    if s.get("stage_count") and not heads:
        x = rows[0]
        return [f"굴뚝 {x['n_total']}곳: " + " · ".join(f"{k} {x[f'n_{k}']}곳" for k in ("초과", "위험", "경고", "주의", "정상", "값 없음")) + ".", *r.notices]
    if vcol is None:  # 단계별 굴뚝 수
        return [f"{'·'.join(heads)} {len(rows)}개 묶음의 단계별 굴뚝 수입니다(굴뚝 {s.get('n_stacks')}곳).", *r.notices]
    if s.get("agg") == "series" or "time" in (s.get("by") or []):
        return [f"{'·'.join(heads[1:]) or '대상'}의 {vcol['label']} 추이입니다(시각 {len({x['g0'] for x in rows})}개).", *r.notices]
    x = rows[0]
    if s.get("agg") == "new" and "n_hit_stacks" in s:  # 새로 넘은 목록: 줄마다 1이라 '가장 높은 곳'이 뜻이 없다
        top = max(rows, key=lambda y: y.get("peak") or 0)
        return [f"새로 넘은 굴뚝은 모두 {s['n_hit_stacks']}곳, 사업장 {s['n_hit_sites']}곳입니다. 표에서 가장 높았던 곳은 {' · '.join(str(top[f'g{i}']) for i in range(len(heads)))}"
                f"(최고 {_n(top.get('peak'), 1)}%, {_t(top['at'])}에 처음 넘음)입니다.", *r.notices]
    unit = vcol.get("unit") or ""
    val = _t(x["v"]) if isinstance(x["v"], datetime) else f"{_n(x['v'], 1)}{unit if unit in ('%', '%p') else (' ' + unit if unit else '')}"
    where = " · ".join(str(x[f"g{i}"]) for i in range(len(heads)))
    who = f", {x['who']}" if x.get("who") and x["who"] != where else ""
    if "n_hit_stacks" in s:
        hit = {"exceed": "초과가 있는 ", "empty": "빈 칸이 있는 "}.get(str(s.get("metric")), "조건에 맞는 ")
        many = f" ({hit}굴뚝은 모두 {s['n_hit_stacks']}곳, 사업장 {s['n_hit_sites']}곳)"
    else:
        many = f" ({s.get('n_rows_total', len(rows))}개 묶음, 굴뚝 {s.get('n_stacks')}곳)" if len(rows) > 1 else ""
    top = "가장 낮은" if s.get("sort") == "low" else "가장 높은"
    lead = f"{top} 곳은 {where}({vcol['label']} {val}{who})입니다." if where else f"{vcol['label']}: {val}{who}."
    return [lead + many, *r.notices]


def render(r: ToolResult) -> str:
    s = r.summary
    if r.tool == "explain" and s.get("text"):  # 용어 뜻(12-08): 정해 둔 문장 그대로(app/glossary.py)
        return str(s["text"])
    if r.tool == "search_law" and s.get("text"):  # 법령 검색: 요약과 출처 줄은 docs_search.compose_text가 만든다
        return str(s["text"])
    if r.status == "needs_input":
        return str((r.needs or {}).get("message") or "조건을 선택해 주십시오.")
    if r.status in ("error", "unsupported"):
        return " ".join(r.notices) or "처리하지 못했습니다."
    lines: list[str] = [r.title] if r.title else []
    if r.tool == "data":  # 조립 조회(12-09, compose.py): 칸이 정한 값 칸(v)을 그대로 읽는다
        lines += _compose_lines(r)
    elif r.tool == "decision_history" and r.status == "ok":  # 판정 흐름(12-09)
        x, when = r.rows[0], r.meta.period_label or "기간"
        changed = f" 마지막으로 바뀐 것은 {_t(x['changed_at'])} 판정({x['changed']}, {x['changed_rule']})입니다." if x.get("changed_at") else f" {when} 동안 단계가 바뀌지 않았습니다."
        many = f" (굴뚝·물질 {s['n']}개는 표에)" if s["n"] > 1 else ""
        lines.append(f"{x['subject']} {x['item']}는 지금 {x['stage']}이고 {_t(x['since'])} 판정부터 약 {_n(x['hours'], 1)}시간 이어졌습니다. "
                     f"{when}에 주의 이상이 {x['n_alert_starts']}번, AI 사전 예측이 {x['n_ai_starts']}번 시작됐습니다.{changed}{many}")
        lines += [n for n in r.notices if n not in lines]
    elif r.tool == "decision_check" and r.status == "ok":  # 예측 대 그 뒤 실측(12-09)
        parts = [f"{k} {s['n_' + k]}" for k in ("맞춤", "놓침", "헛예측", "맞음(진입 없음)", "결과 대기", "대상 아님", "판단 불가") if s.get("n_" + k)]
        lines.append(f"{r.meta.period_label or '기간'}의 판정 {s['n']}건: " + " · ".join(parts) + ".")
        x = r.rows[0]
        if x["verdict"] in ("놓침", "헛예측", "맞춤"):
            lines.append(f"예: {x['subject']} {x['item']} {_t(x['at'])} 판정은 '{x['said']}'였고, 그 뒤 60분 실측 최고는 {_n(x['max_after'], 1)}%({x['grade_after']})라 {x['verdict']}입니다.")
        lines += [n for n in r.notices if n not in lines]
    elif r.tool in ("stack_value",):
        lines += _value_lines(r)
    elif r.tool == "margin":
        if r.status == "ok" and "margin_pct" in s:
            over = s.get("over", is_exceed(s["ratio_pct"]))
            rest = "이미 기준을 넘었습니다" if over else f"기준까지 {_n(s['margin_pct'], 1)}%(약 {_n(s['margin_ppm'])} {_u(r)}) 남았습니다"
            lines.append(f"{r.meta.item}의 가장 최근 정상 값은 {_n(s['value'])} {_u(r)}으로 허용기준의 {_n(s['ratio_pct'], 1)}%이고, {rest}.{_at(r, s.get('at'))}")
        else:
            lines += _value_lines(r)
    elif r.tool == "list_by_condition":
        what = "허용기준을 넘은" if s["condition"] == "exceed" else f"기준의 {int(s['threshold'])}% 이상 100% 미만인"
        basis = ", 가장 최근 측정분(30분 한 칸) 기준" if s.get("basis") == "latest" else ""
        if r.status == "empty":
            lines.append("이 범위·기간에는 정상 숫자 관측이 있는 굴뚝이 없습니다.")
        elif s["n_listed"] == 0:
            lines.append(f"{what} 굴뚝은 없습니다. (정상 값이 있던 굴뚝 {s['n_reporting']}곳 중{basis})")
        elif s["limited"]:
            lines.append(f"{what} 굴뚝은 {s.get('n_matched', s['n_listed'])}곳{_sites(s)}입니다. (정상 값이 있던 굴뚝 {s['n_reporting']}곳 중{basis}, 표는 비율 높은 {s['n_listed']}곳)")
        else:
            lines.append(f"{what} 굴뚝은 {s['n_listed']}곳{_sites(s)}입니다. (정상 값이 있던 굴뚝 {s['n_reporting']}곳 중{basis})")
    elif r.tool in ("rank_stacks", "site_stacks"):
        if r.rows:
            cap = ", 최대 40곳까지" if len(r.rows) >= 40 else ""
            head = _rank_head(r) if r.tool == "rank_stacks" else ""
            lines.append(f"{head} (표 {len(r.rows)}곳{cap})" if head else f"굴뚝 {len(r.rows)}곳을 표에 담았습니다." + (f" ({cap[2:]})" if cap else ""))
    elif r.tool == "gap_runs":
        if s["n_runs"] == 0:
            lines.append("이 기간에는 비어 있는 구간이 없습니다.")
        else:  # noqa: PLR5501
            why = ", ".join(f"{k} {v}칸" for k, v in s["by_reason"].items())
            lines.append(f"비어 있는 구간은 {s['n_runs']}개, 모두 {s['n_gap_slots'] * 30}분입니다. ({why}, 기간 전체 {s['n_slots']}칸)")
    elif r.tool == "empty_cells":
        lines += _empty_lines(r)
    elif r.tool == "limit_status":
        lines += _limit_lines(r)
    elif r.tool == "reception":
        if r.status == "ok":
            lines.append(f"굴뚝 {s['n_stacks']}곳의 정상 수신률은 {_n(s['rate_all_pct'], 1)}%입니다. (표 {s['n_listed']}곳)")
    elif r.tool == "trend":
        if r.rows and s.get("top_stack"):  # 사업장 굴뚝별 추이(12-08 C-1)
            more = f", 표에는 {s['n_listed']}개" if s.get("n_listed") != s.get("n_stacks") else ""
            lines.append(f"굴뚝 {s['n_stacks']}개{more} 중 기간에 가장 높았던 곳은 {s['top_stack']}(기준 대비 최고 {_n(s['max_ratio_pct'], 1)}%)입니다. (시각 {s['n_points']}개)")
        elif r.rows:
            head = _trend_head(r) or "정상 값이 있는 점이 없습니다."
            lines.append(f"{head} (점 {s['n_points']}개)")
    elif r.tool == "last_ok":
        if r.status == "ok":
            ago = f" (약 {s['minutes_ago']}분 전)" if s.get("minutes_ago") is not None else ""
            lines.append(f"마지막 정상 값은 {_t(s['at'])}{ago}의 {_n(s['value'])} {_u(r)}(허용기준의 {_n(s['ratio_pct'], 1)}%)입니다.")
    elif r.tool == "stack_summary":
        lines.append("현재값·오늘 최고·어제 평균을 표로 정리했습니다.")
    elif r.tool == "now_status":
        if r.status == "ok":
            for x in r.rows[:5]:
                val = f"{_n(x['value'])} {x['unit']}" if x["value"] is not None else "값 없음"
                pct = f"(허용기준의 {_n(x['ratio_pct'], 1)}%, {x['grade']})" if x["ratio_pct"] is not None else f"({x['state']})"
                lines.append(f"{x['subject']} {x['item']} {val}{pct}, {_t(x['at'])} 측정분")
            if len(r.rows) > 5:
                lines.append(f"나머지는 표에 있습니다(모두 {s['n_rows_total']}행).")
        lines += [n for n in r.notices if n not in lines]
    elif r.tool in ("events", "missing", "stages", "needs_check", "place_list"):  # 반복형 에이전트의 사실 조회: 첫 문장은 조회가 만든다
        lines += [s["line"], *r.notices]
    elif r.tool == "place_counts":
        if r.status == "ok":
            lines.append(f"사업장 {s['n_sites']}곳, 굴뚝 {s['n_stacks']}곳입니다.")
    elif r.tool == "site_info":
        if r.status == "ok":
            where = f"{s['region']} · " if s.get("region") else ""
            lines.append(f"{where}주소 {s['address'] or '자료에 없음'}, 굴뚝 {s['n_stacks']}개입니다.")
    elif r.tool in ("signal", "favorites", "region_view"):
        if r.status == "ok":
            c = s["counts"]
            basis = "가장 최근 정상 값" if s["basis"] == "latest" else "기간 중 최대 비율"
            listed = f", 표는 정상이 아닌 {s['n_listed']}곳" if s["n_listed"] else ""
            lines.append(
                f"굴뚝 {s['n_stacks']}곳 중 초과 {c['초과']}곳 · 근접 {c['근접']}곳 · 정상 {c['정상']}곳 · 자료 없음 {c['자료 없음']}곳입니다. ({basis} 기준, 근접은 기준 {int(s['near_pct'])}% 이상{listed})"
            )
    elif r.tool == "first_seen":
        if r.status == "ok":
            ok = f", 처음 정상 값은 {_t(s['first_ok'])}" if s.get("first_ok") else ", 정상 값은 아직 없습니다"
            lines.append(f"이 굴뚝 자료는 {_t(s['first_row'])}부터 있습니다{ok}. (모두 {s['n_rows']}칸)")
    elif r.tool == "screen":  # 화면과 같은 묶음(12-08 C-2)
        at = _t(r.meta.as_of) if r.meta.as_of else "최신"
        if "n_matched" in s:  # 상승 추세 알림
            if r.status == "ok":
                x = r.rows[0]
                lines.append(f"최근 {s['hours']}시간 상승 추세 알림은 {s['n_matched']}곳입니다. 가장 앞은 {x['subject']}로 {_n(x['prev_pct'], 1)}% → {_n(x['ratio_pct'], 1)}%(+{_n(x['delta_pp'], 1)}%p, 지금 {x['grade']})입니다.")
            else:
                lines.append(f"최근 {s['hours']}시간 안에 {_n(s['min_delta_pp'], 0)}%p 이상 오른 곳(초과 제외)은 없습니다.")
        elif r.status == "ok":
            by = ", ".join(f"{g} {s['n_' + g]}곳" for g in ("초과", "위험", "경고", "주의") if s.get("n_" + g))
            x = r.rows[0]
            head = f"{at} 기준 주의 이상 사업장은 {s['n_alert_sites']}곳({by})입니다."
            if "n_ai_sites" in s:
                head += f" 이와 따로 AI 사전 예측이 있는 사업장은 {s['n_ai_sites']}곳입니다."
            lines.append(head + f" 가장 앞은 {x['subject']}({x['grade']}, {_n(x['ratio_pct'], 1)}%)입니다.")
        else:
            ai = f" AI 사전 예측이 있는 사업장은 {s['n_ai_sites']}곳입니다." if s.get("n_ai_sites") else ""
            lines.append(f"{at} 기준 주의 이상(기준의 70% 이상) 사업장은 없습니다.{ai}")
        lines += [n for n in r.notices if n not in lines]  # 기준(화면과 같음)·배지 단위·잘림 안내는 늘 함께
    elif r.tool == "why_now":  # '왜 지금 초과로 나와?'(12-07 결정 틀): 판단 근거만, 원인은 추정하지 않는다
        if r.status != "ok":
            last = f" 마지막 정상 값은 {_t(s['last_ok'])}입니다." if s.get("last_ok") else ""
            lines.append(f"가장 최근 측정분에 정상 값이 없어 지금 상태를 판단할 수 없습니다.{last}")
        else:
            head = f"가장 최근에 받은 {_t(s['at'])} 측정값(30분 평균)이 {_n(s['value'])} {_u(r)}으로 허용기준 {_n(s['limit_value'])} {_u(r)}의 {_n(s['ratio_pct'], 1)}%"
            if s["state"] == "초과":
                text = head + "라 초과로 안내했습니다."
                if s.get("since") and s["since"] != s["at"]:
                    text += f" {_t(s['since'])}부터 넘은 상태가 이어지고 있습니다."
            elif s["state"] == "근접":
                text = head + "로 초과는 아니며, 기준의 90% 이상이라 근접입니다."
            else:
                text = head + "로 지금은 초과가 아닙니다."
            if s.get("gap_hours"):
                text += f" 그 전 {_n(s['gap_hours'], 1)}시간은 {s['gap_reason']} 상태로 값이 없었고, {_t(s.get('since') or s['at'])} 값은 그 뒤 처음 들어온 값입니다."
            if s.get("extreme"):
                text += " 기준의 200%를 넘는 값이라 측정기 이상일 수 있어 확인해 주십시오."
            lines.append(text + " 측정값은 한국환경공단 공개 자료(CleanSYS)를 받은 것이며, 설비 원인은 이 자료로 알 수 없습니다.")
    elif r.tool == "surge":
        when = r.meta.period_label or "최근"
        tail = f"(굴뚝 {s['n_stacks']}곳 중 30분·1시간 전 값이 없어 계산할 수 없던 곳 {s['n_uncomputed']}곳)" if s.get("n_uncomputed") else f"(굴뚝 {s['n_stacks']}곳)"
        if r.status == "ok":
            x = r.rows[0]
            lines.append(f"{when}에 급등한 굴뚝은 {s['n_matched']}곳입니다. 가장 크게 오른 곳은 {x['subject']}로 {_t(x['at'])}에 {x['gap']} 전 {_n(x['before_pct'], 1)}% → "
                         f"{_n(x['after_pct'], 1)}%(" + (f"{_n(x['times'], 1)}배" if not isinstance(x["times"], str) else "0에서 오름, 배수 계산 불가") + f", +{_n(x.get('delta_pp'), 1)}%p)입니다. {tail}")
        elif s.get("n_stacks") is not None:
            lines.append(f"{when}에 급등한 굴뚝은 없습니다. {tail}")
        lines += [n for n in r.notices if n.startswith("급등:") and n not in lines]
    elif r.tool == "hour_pattern":
        if r.status == "ok":
            many = f", 굴뚝 {s['n_stacks']}곳 평균" if s["n_stacks"] > 1 else ""
            if s["peak_mean"] == s["low_mean"]:  # 값이 모두 같으면 '00시가 가장 높고 00시가 가장 낮다'가 된다(12-05)
                lines.append(f"시간대별 평균이 모두 {_n(s['peak_mean'])} {_u(r)}으로 시간대에 따른 차이가 없습니다. (정상 값 {s['n_values']}건{many})")
            else:
                lines.append(f"시간대별 평균은 {s['peak_hour']}가 {_n(s['peak_mean'])} {_u(r)}으로 가장 높고 {s['low_hour']}가 {_n(s['low_mean'])} {_u(r)}으로 가장 낮습니다. (정상 값 {s['n_values']}건{many})")
    elif r.tool == "signal_groups":
        if s.get("min_stacks"):  # 굴뚝 N개 이상 사업장(12-07): 묻는 사실(사업장 수·가장 많은 곳)을 먼저
            if r.rows:
                top = r.rows[0]
                lines.append(f"굴뚝이 {s['min_stacks']}개 이상인 사업장은 {s['n_sites']}곳입니다. 가장 많은 곳은 {top['group']} {top['n_stacks']}개입니다.")
            else:
                lines.append(f"굴뚝이 {s['min_stacks']}개 이상인 사업장은 없습니다.")
        if r.status == "ok":
            c = s["counts"]
            word = {"site": "사업장", "stack": "사업장", "sido": "시도"}.get(s["group_by"], "시군구")
            basis = "가장 최근 정상 값" if s["basis"] == "latest" else "기간 중 최대 비율"
            groups = f"사업장 {s['n_sites']}곳" if s["group_by"] in ("site", "stack") else f"사업장 {s['n_sites']}곳, {word} {s['n_groups']}곳"  # 사업장별이면 한 번만(12-07 운영: '사업장 29곳, 사업장 29곳')
            lines.append(f"굴뚝 {s['n_stacks']}곳({groups}) 중 "
                         f"초과 {c['초과']}곳 · 근접 {c['근접']}곳 · 정상 {c['정상']}곳 · 자료 없음 {c['자료 없음']}곳입니다. ({basis} 기준)")
    elif r.tool == "exceed_history":
        if r.status == "ok":
            if s["n_exceeding"] == 0:
                lines.append(f"허용기준을 넘은 굴뚝은 없습니다. (정상 값이 있던 굴뚝 {s['n_reporting']}곳 중)")
            else:
                lines.append(f"정상 값이 있던 굴뚝 {s['n_reporting']}곳 중 {s['n_exceeding']}곳이 허용기준을 넘었고, 이어진 구간 기준 모두 {s['total_events']}번입니다.")
    elif r.tool == "exceed_duration":
        if r.status == "ok":
            if s["n_events"] == 0:
                lines.append("이 기간에는 허용기준을 넘은 칸이 없습니다.")
            else:
                lines.append(f"허용기준을 넘은 구간은 {s['n_events']}번, 합계 {s['total_minutes']}분이고 가장 길게 이어진 것은 {s['longest_minutes']}분입니다. (30분 칸 단위)")
    elif r.tool == "excluded":
        if r.status == "ok":
            if s["n_slots"] == 0:
                lines.append("이 기간에는 상태 코드로 계산에서 빠진 칸이 없습니다.")
            else:
                why = ", ".join(f"{k} {v}칸" for k, v in s["by_reason"].items())
                top = r.rows[0] if s.get("group_by") in ("stack", "site", "sigungu") and r.rows else None
                most = f"이고 가장 많은 곳은 {top['group']}({top['slots']}칸, {top['minutes']}분)" if top else ""
                lines.append(f"정상 값이 아닌 칸은 모두 {s['n_slots']}칸({s['n_slots'] * 30}분){most}입니다. ({why})")
    elif r.tool == "compare":
        if r.status == "ok":
            word = {"mean": "평균", "max": "최댓값", "min": "최솟값"}[s["measure"]]
            va, vb, diff = s["value_a"], s["value_b"], s["diff"]
            if diff is None:  # 어느 쪽이 비었는지 말한다(12-05: 한쪽만 비었는데 '모두'라고 함)
                if va is None and vb is None:
                    lines.append(f"{word}을 A와 B 모두에서 계산하지 못해 차이를 말씀드릴 수 없습니다.")
                else:
                    gone, have, hv = ("A", "B", vb) if va is None else ("B", "A", va)
                    lines.append(f"{gone}는 정상 값이 없어 {word}을 계산하지 못했습니다({have}는 {_n(hv)} {_u(r)}). 그래서 차이를 말씀드릴 수 없습니다.")
            else:
                pct = "" if s["diff_pct"] is None else f"({_n(abs(s['diff_pct']), 1)}%)"
                direction = "높습니다" if diff > 0 else "낮습니다"
                move = "같습니다" if diff == 0 else f"{_n(abs(diff))} {_u(r)}{pct} {direction}"
                lines.append(f"{word}은 A가 {_n(va)} {_u(r)}, B가 {_n(vb)} {_u(r)}으로 B가 A보다 {move}. (정상 관측만으로 계산)")
    elif r.tool == "overnight":
        if r.status == "ok":
            c = s["counts"]
            lines.append(
                f"{r.meta.period_label} 동안 굴뚝 {s['n_stacks']}곳 중 새로 기준을 넘은 곳 {c['새로 초과']}곳, 기준 아래로 내려온 곳 {c['기준 아래로 내려옴']}곳, 정상 수신이 끊긴 곳 {c['새로 미수신']}곳입니다."
            )
    elif r.tool == "region_compare":
        if r.status == "ok":
            if s["few"]:
                lines.append(f"{s['region']}에서 비교할 수 있는 사업장이 {s['n']}곳뿐이라 위치를 말씀드리기 어렵습니다. (이 사업장의 기준 대비 평균 {_n(s['mine_pct'], 1)}%)")
            else:
                lines.append(
                    f"{s['region']}({s['level']}) 정상 값이 있는 사업장 {s['n']}곳 중 이 사업장의 기준 대비 평균은 {_n(s['mine_pct'], 1)}%로 높은 쪽부터 {s['rank']}번째입니다. "
                    f"(같은 범위 중앙값 {_n(s['median'], 1)}%, 최저 {_n(s['min'], 1)}% ~ 최고 {_n(s['max'], 1)}%. 순서는 값의 위치일 뿐 좋고 나쁨이 아님)"
                )
    elif r.tool == "device_suspect":
        if r.status == "ok":
            lines.append(f"점검한 {s['n_checks']}가지 중 {s['n_flags']}가지에서 확인할 단서가 있습니다. (이 결과만으로 측정기 이상을 판정하지 않음)")
    elif r.tool == "period_report":
        if r.status == "ok":
            lines += _report_short(r)
    elif r.tool == "month_card":
        if r.status == "ok":
            lines.append(
                f"{s['n_stacks']}곳의 초과 횟수는 {s['events_now']}번(비교 기간 {s['events_prev']}번), 최고값은 {_n(s['max_now'])} {_u(r)}(비교 기간 {_n(s['max_prev'])} {_u(r)}), "
                f"수신률은 {_fr(s.get('rate_now_raw', s['rate_now']))}%(비교 기간 {_fr(s.get('rate_prev_raw', s['rate_prev']))}%)입니다. (비교 기간 {s['prior_label']})"
            )
    elif r.tool == "complaint":
        if r.status == "ok":
            why = ", ".join(f"{k} {v}칸" for k, v in s["excluded_reasons"].items()) or "없음"
            lines.append(f"{s['site']}의 기간 전체 {s['expected_slots']}칸 중 상태 코드로 빠진 칸은 {why}입니다. (굴뚝별 값·상태는 표, 행이 없는 칸은 수신 기록 없음)")
    elif r.tool == "decision_status":  # AI 판정(spec 324): 실측과 모델 추정을 한 줄 안에서도 나눠 적는다
        if r.status == "ok":
            lines += _decision_lines(r)
    elif r.tool == "forecast":
        if r.status == "ok" and s.get("entry"):
            x = r.rows[0]
            lines.append(f"60분 안에 위험(기준의 90%)에 들어설 것으로 예측한 굴뚝은 {s['n_ai_warn']}곳입니다(이미 위험·초과인 곳은 뺌). "
                         f"점수가 가장 높은 곳은 {x['stack']} {x['item']}(진입 점수 {x['score']}, 판정 때 실측 {_n(x['ratio_pct'], 1)}%)입니다.")
            lines += [n for n in r.notices if n not in lines]
        elif r.status == "ok":
            lines.append(
                f"{r.meta.item} 주의 이상 {s['n_alert']}곳(실측)" + (f", AI 사전 예측 {s['n_ai_warn']}곳(모델이 60분 안 기준 90% 진입 예측)" if s.get("n_ai_warn") else "")
                + f", 60분 안 진입 확률 {s['threshold_pct']}% 이상 {s['n_prob']}곳(모델 추정, 참고)입니다. "
                f"(표 {len(r.rows)}곳, 단계·확률 높은 순)"
            )
    elif r.tool == "find":
        if r.rows:
            lines.append(f"{len(r.rows)}곳을 찾았습니다.")
    if r.status == "empty" and r.tool not in ("stack_value", "list_by_condition"):
        lines += [n for n in r.notices if n not in lines]  # 값이 없을 때는 왜 없는지(도구가 적은 이유)를 그대로 보여 준다
    lines += [n for n in r.notices if "극단값" in n and n not in lines]
    if (r.summary or {}).get("filter"):  # 표 거르기(2026-12-05): 위 문장의 개수는 거르기 전이라 남긴 수를 꼭 함께 적는다
        lines += [n for n in r.notices if ("남겼습니다" in n or "조건에 맞는 곳이 없습니다" in n) and n not in lines]
    if r.tool in ("decision_status", "forecast") and r.status == "ok":  # 늦어짐·확률·근거 후보 안내는 항상 적는다
        lines += [n for n in r.notices if n not in lines]
    if r.tool in ("month_card", "complaint") or (r.tool == "period_report" and r.status != "ok"):  # 리포트는 기준·지연 안내·'참고용' 문구를 항상 적는다(spec 322 FR-3). 운영 요약은 받을 내용 줄과 '자세히 보기'에 있다
        lines += [n for n in r.notices if n not in lines]
    if r.tool not in ("period_report",):  # 리포트는 첫 줄에 자료 기준 시각이 있어 같은 말을 두 번 쓰지 않는다
        lines.append(_footer(r))
    return "\n".join(x for x in lines if x)
