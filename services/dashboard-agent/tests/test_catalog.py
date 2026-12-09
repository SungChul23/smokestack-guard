"""카드 카탈로그(app/catalog/cards.json) 시험. DB·모델 없이 돈다.

지키는 것
1. 카탈로그가 스스로 맞다(없는 칸·없는 도구·잘못된 기본값이 없다).
2. 모든 카드·모든 갈래가 만든 칸이 그 도구가 받는 칸 안에 든다(화면 → 서버 → 도구가 어긋나지 않는다).
3. 모델에게 보내는 도구 목록은 이번 정리로 한 글자도 바뀌지 않았다(바뀌면 도구 선택 평가를 다시 해야 한다).
4. 모델용 기본값(llm_schema.DEFAULTS)과 카드 기본값이 같다.
5. 예전 카드 id로 만든 계획(저장된 계획·모델의 request_form)도 그대로 실행된다.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from app.tools import catalog as C
from app.tools.law_cards import ALLOWED as LAW_ALLOWED
from app.tools.llm_schema import DEFAULTS, build_tools
from app.tools.plan_call import TOOLS

FIX = Path(__file__).parent / "fixtures"
CAT = C.load()
DUMMY = {"text": "가나", "date": "2026-11-30", "datetime": "2026-11-30T10:00"}


def tool_args(tool: str) -> set[str]:
    if tool in TOOLS:
        return set(TOOLS[tool].args)
    return set(LAW_ALLOWED[tool])


def with_target(args: dict) -> dict:
    """'선택한 …' 범위는 화면이 target을 붙인다."""
    a = dict(args)
    if a.get("scope") == "stack_selected":
        a["target"] = "S1:1"
    if a.get("scope") == "site_selected":
        a["target"] = "S1"
    return a


def filled(card: dict, args: dict) -> dict:
    """보이는 필수 칸 중 기본값이 없는 글·날짜 칸을 시험값으로 채운다."""
    a = C.with_defaults(card, args)
    for _ in range(3):
        for cs in C.visible_slots(card, a):
            t = CAT.slots[cs["slot"]]["type"]
            if cs["slot"] not in a and t in DUMMY:
                a[cs["slot"]] = DUMMY[t]
        a = C.with_defaults(card, a)
        a = {k: v for k, v in a.items() if any(cs["slot"] == k for cs in C.visible_slots(card, a))}  # 화면처럼 보이는 칸만 보낸다
    return with_target(a)


def combos(card: dict):
    """보이기·규칙·갈래를 정하는 칸의 모든 값 조합."""
    keys = set()
    for cs in card["slots"]:
        keys |= set((cs.get("visibleWhen") or {}).keys())
    for r in card.get("rules", []):
        keys |= set(r["if"]) | set(r["require"])
    if card.get("route"):
        keys.add(card["route"]["by"])
    keys = sorted(k for k in keys if any(cs["slot"] == k for cs in card["slots"]))
    lists = [[c["id"] for c in C.choices_of(CAT, next(cs for cs in card["slots"] if cs["slot"] == k)) if c.get("ready") is not False] for k in keys]
    for vals in itertools.product(*lists):
        yield dict(zip(keys, vals, strict=True))


READY = [c for c in CAT.cards.values() if c["readiness"] == "ready"]


# ── 1. 카탈로그 자체 ─────────────────────────────────────────
def test_cards_use_defined_slots_and_categories():
    cats = {c["id"] for c in CAT.categories}
    for card in CAT.cards.values():
        assert card["category"] in cats, card["id"]
        assert card["engine"] in ("db", "law_fixed", "law_search"), card["id"]
        for cs in card["slots"]:
            assert cs["slot"] in CAT.slots, (card["id"], cs["slot"])
            d = CAT.slots[cs["slot"]]
            if d["type"] == "enum":
                assert C.choices_of(CAT, cs), f"{card['id']}.{cs['slot']}: 선택지가 없다"
            if "default" in cs and d["type"] in ("enum", "time30") and cs["default"] != "":
                ids = [c["id"] for c in C.choices_of(CAT, cs) if c.get("ready") is not False]
                assert cs["default"] in ids, f"{card['id']}.{cs['slot']} 기본값 {cs['default']}이 고를 수 있는 값이 아니다"
            for k in cs.get("visibleWhen") or {}:
                assert any(x["slot"] == k for x in card["slots"]), f"{card['id']}.{cs['slot']}: visibleWhen이 없는 칸 {k}를 본다"


def test_ready_cards_have_tools_and_routes_point_to_tools():
    for card in READY:
        assert card.get("tool"), card["id"]
        assert card["tool"] in TOOLS or card["tool"] in LAW_ALLOWED, card["id"]
        for hit in (card.get("route") or {}).get("to", {}).values():
            assert hit["tool"] in TOOLS or hit["tool"] in LAW_ALLOWED, (card["id"], hit)


def test_aliases_point_to_cards():
    for old, a in CAT.aliases.items():
        assert old not in CAT.cards, f"별칭 {old}이 카드 id와 겹친다"
        assert a["card"] in CAT.cards, old


def test_every_tool_is_reachable_from_some_card():
    """서버에 있는데 화면에서 부를 수 없는 도구가 없다(why_empty는 gaps와 같아 지웠다, spec 325)."""
    reach = set()
    for card in READY:
        reach.add(card["tool"])
        reach |= {h["tool"] for h in (card.get("route") or {}).get("to", {}).values()}
    from app.tools.plan_call import AGENT_ONLY

    assert set(TOOLS) - reach - AGENT_ONLY == set()  # 에이전트 전용(카드 없음)은 명시한 것만
    assert set(LAW_ALLOWED) - reach == set()


# ── 2. 카드 → 도구 칸 ────────────────────────────────────────
@pytest.mark.parametrize("card", READY, ids=lambda c: c["id"])
def test_all_branches_fit_tool_args(card):
    ran = 0
    for combo in combos(card):
        p = C.prepare({"card": card["id"], "args": filled(card, combo)})
        if p.status != "ok":
            assert p.status == "error"  # 규칙이 막은 조합
            continue
        ran += 1
        extra = set(p.args) - tool_args(p.tool)
        assert not extra, f"{card['id']} {combo} → {p.tool}가 받지 않는 칸 {extra}"
    assert ran, f"{card['id']}: 실행되는 조합이 하나도 없다"


def test_starters_and_drawer_cards_prepare():
    for p in [*CAT.starters, *CAT.drawer.values()]:
        r = C.prepare({"card": p["card"], "args": with_target(p["args"])})
        assert r.status == "ok", (p["id"], r.notices)


# ── 3·4. 모델 쪽 ─────────────────────────────────────────────
def test_llm_tool_list_unchanged():
    # 2026-12-01 갱신: 화면 선택 대상(stack_selected·site_selected, prompt 규칙 3)을 모델 범위에 더했다.
    # 2026-12-01 갱신: request_form에 known(질문에서 말한 값 → 폼에 고정)을 더했다.
    # 2026-12-02 갱신: request_form 카드 선택지에 카드 전용 카드(비교·밤사이·초과 이력·성적표·보고 등)를 더했다(R1 기능 맞추기).
    # 2026-12-02 갱신: value·stack_summary·trend·site_view·reception 설명에 '언제 쓰는지'와 이웃 도구와의 경계를 적었다(어려운 문항 57개: 38 → 57, 로컬 브릿지).
    # 2026-12-03 갱신: rank·attention·reception에 이어 보기(then) 칸, date 설명에 상대 날짜 계산을 더했다(cases_chain.py, 로컬 브릿지).
    # 2026-12-03 갱신: date 설명을 '[날짜표]에서 고른다'로(실제 Haiku가 지난주 화요일을 틀림, 날짜표는 chat._context_block).
    # 2026-12-03 갱신: 카드 전용 목록(request_form 설명)에 AI 판정 카드(forecast·decision·alert_cause, spec 324)가 들어갔다.
    # 2026-12-04 갱신: period에 week(지난 7일), rank에 metric(value·ratio)을 더했다(운영 147턴: 일주일을 3일로 줄임, '비율'을 ppm 순으로 답함).
    # 2026-12-05 갱신: scope에 sites_named(이름이 맞는 사업장 전부, '모든 하이닉스')를 더했다(범위가 any인 도구).
    # 2026-12-05 갱신: 목록 도구(attention·rank·reception·site_view)에 filter(결과 거르기, 코드가 적용).
    # 2026-12-05 갱신: filter에 region_not과 예시, hour_pattern 범위에 stack_named(재설계: 문구 규칙 대신 도구 설명 예시).
    # 2026-12-05 갱신: 이어 보기(then) 기간에 week, 집계에 median·stddev(측정: '그중 1위 굴뚝 지난 7일 추이'가 막힘).
    # 2026-12-05 갱신: hour_pattern(시간대별 패턴), value measure에 median·stddev, last_ok view(first), 세세한 기간·시각 칸(date_from·date_to·time_from·time_to).
    # 2026-12-06 갱신: search_law에 docs(법령 Agent가 [문서 목록]에서 고른 문서 id, 검색 시험 20문항 19→23/32).
    # 2026-12-06 갱신: limit_status(기준 대비 현황 — 넘은·가까운 곳·횟수·이어진 시간·새로 넘음을 한 조회로)와 look 칸, 이어 보기 출발에 limit_status·empty_cells.
    # 2026-12-06 갱신: empty_cells(빈 칸 현황 — 끊김·공백·미수신·가동중지·점검·왜 비었나·언제부터를 한 조회로)와 focus 칸.
    # 2026-12-06 갱신: site_view scope에 sites_named(여러 사업장 굴뚝들을 한 표로, 계획 측정 94문항에서 모델이 이미 그렇게 부름).
    # 2026-12-07 갱신: empty_cells 설명에 '자주 끊긴 → focus=breaks'(측정: '자주 끊긴 굴뚝 top 5'가 empty로 감).
    # 2026-12-07 갱신: empty_cells focus에 breaks(값 있음 → 없음 끊김 횟수)와 top_n(운영: '자주 끊긴 굴뚝 top 5'에 안 들어온 굴뚝이 1위, 40곳).
    # 2026-12-07 갱신: signal에 min_stacks(굴뚝 N개 이상 사업장, 운영: '굴뚝 개수가 5개 이상 되는 사업장'에 무관한 상태 표).
    # 2026-12-07 갱신: surge(급등 — 최근 N시간 30분·1시간 전보다 1.5배, 그 칸이 기준 70% 초과일 때만)와 hours 칸.
    # 2026-12-07 갱신: period에 this_week(이번 주 월~지금)·last_week(지난주 월~일)를 더했다(운영: '이번주 경기도 초과'를 지난 7일로 답함).
    # 2026-12-07 갱신: rank metric 기본을 ratio(기준 대비 %)로, ppm 순은 'ppm·농도·측정값 크기'를 말할 때만(운영: 울산 1위가 81%, 128% 초과 굴뚝은 아래).
    # 2026-12-08 갱신: limit_status에 grade·or_above·at_least(지금 측정값 등급·초과 포함)를 모델 칸으로(낱말 보정 fixups를 지움).
    # 2026-12-08 갱신: trend 설명에 '사업장 하나면 굴뚝별'(튜토리얼 예시 '○○ 사업장 오늘 추세', C-1).
    # 2026-12-09 갱신: decision_status view에 history(지난 판정 흐름)·check(예측 대 그 뒤 실측)와 설명(판정 이력은 이제 있다).
    # 도구 선택 정확도는 생성 문항으로 다시 재지 않는다 — 운영 질의 기록(spec 323)의 반응 신호로 본다.
    now = json.loads(json.dumps(build_tools(), ensure_ascii=False, sort_keys=True))
    before = json.loads((FIX / "llm_tools_snapshot.json").read_text(encoding="utf-8"))
    assert now == before, "모델 도구 목록이 바뀌었다: 도구 선택 평가를 다시 하고 스냅숏을 갱신한다"


@pytest.mark.parametrize("tool", sorted(set(DEFAULTS) - {"hour_pattern", "empty_cells", "limit_status", "surge"}))  # 에이전트 전용(카드 없음)
def test_llm_defaults_match_card_defaults(tool):
    """모델이 비운 칸의 기본값 = 그 도구를 부르는 카드의 기본값(범위는 제외: 카드는 '선택한 …'이 기본)."""
    paths = C.cards_for_tool("gaps" if tool == "why_empty" else tool)
    assert paths, tool
    for card_id, fixed in paths:
        card = CAT.cards[card_id]
        d = {cs["slot"]: cs.get("default") for cs in card["slots"]} | fixed
        for k, v in DEFAULTS[tool].items():
            if k == "scope" or k not in d:
                continue
            if k == "measure" and card_id == "value" and tool == "margin":
                continue
            assert str(d.get(k)) == str(v), f"{tool}.{k}: 모델 {v} ≠ 카드 {card_id} {d.get(k)}"


# ── 5. 예전 계획 ─────────────────────────────────────────────
@pytest.mark.parametrize("plan", json.loads((FIX / "card_plans_v1.json").read_text(encoding="utf-8")), ids=lambda p: p["card"])
def test_old_plans_still_run(plan):
    r = C.prepare(plan)
    assert r.status == "ok", r.notices
    assert set(r.args) <= tool_args(r.tool)


def test_old_ids_land_on_same_tool():
    expect = {"favorites": "signal", "region_view": "signal", "margin": "margin", "when": "value", "why_empty": "gaps",
              "site_view": "site_view", "site_info": "site_info", "exceed_history": "exceed_history", "exceed_duration": "exceed_duration",
              "devices": "devices", "center_rule": "center_rule", "law_faq": "law_faq"}
    plans = {p["card"]: p for p in json.loads((FIX / "card_plans_v1.json").read_text(encoding="utf-8"))}
    for old, tool in expect.items():
        assert C.prepare(plans[old]).tool == tool, old
    assert C.prepare(plans["when"]).args["measure"] == "peak_time"


# ── 규칙 ─────────────────────────────────────────────────────
def test_server_rejects_what_the_screen_would():
    bad = [
        ({"card": "value", "args": {"scope": "stack_selected", "target": "S1:1", "measure": "last", "period": "h24"}}, "최신 값"),
        ({"card": "value", "args": {"scope": "stack_selected", "target": "S1:1", "measure": "max", "period": "latest"}}, "기간을 정해야"),
        ({"card": "attention", "args": {"scope": "stack_named", "name": "가나"}}, "'범위' 값이 올바르지 않습니다"),
        ({"card": "attention", "args": {"pollutant": "dust"}}, "아직 볼 수 없습니다"),
        ({"card": "attention", "args": {"condition": "near", "threshold": 30}}, "50~100"),
        ({"card": "attention", "args": {"bogus": 1}}, "받지 않는 칸"),
        ({"card": "exceed", "args": {"show": "duration", "scope": "national"}}, "굴뚝 하나"),
        ({"card": "report", "args": {"kind": "range", "scope": "site_selected", "target": "S1", "date_from": "2026-11-01", "date_to": "2026-11-02", "time_from": "07:15"}}, "'시작 시각' 값"),
        ({"card": "rank", "args": {"period": "date", "date": "11/30"}}, "YYYY-MM-DD"),
    ]
    for plan, msg in bad:
        r = C.prepare(plan)
        assert r.status == "error" and any(msg in n for n in r.notices), (plan, r.notices)


def test_law_limits_allows_pollutants_without_data():
    r = C.prepare({"card": "limits", "args": {"pollutant": "dust"}})
    assert r.status == "ok" and r.tool == "limits"


def test_waiting_cards_are_unsupported_not_errors():
    for card in CAT.cards.values():
        if card["readiness"] == "waiting":
            r = C.prepare({"card": card["id"], "args": {}})
            assert r.status == "unsupported" and card["waitFor"] in r.notices[0]


def test_stale_screen_is_told_to_reload():
    r = C.prepare({"card": "attention", "args": {"bogus": 1}, "version": "old"})
    assert any("새로고침" in n for n in r.notices)
    assert C.prepare({"card": "attention", "args": {}, "version": "old"}).status == "ok"  # 실행되는 계획은 그냥 실행한다


def test_hidden_slots_are_not_sent_and_route_slot_dropped():
    r = C.prepare({"card": "site", "args": {"show": "info", "scope": "site_selected", "target": "S1"}})
    assert r.tool == "site_info" and set(r.args) == {"scope", "target"}
    r = C.prepare({"card": "rules_quick", "args": {"subject": "report"}})
    assert (r.tool, r.args, r.engine) == ("law_faq", {"faq": "report"}, "law_fixed")


@pytest.mark.parametrize("plan", json.loads((FIX / "card_plans.json").read_text(encoding="utf-8")), ids=lambda p: p["card"])
def test_screen_plans_run(plan):
    """화면 시험과 같은 파일(scripts/gen_card_doc.py가 만든다): 준비된 카드마다 기본값 계획 하나."""
    r = C.prepare(plan)
    assert r.status == "ok", r.notices
    assert set(r.args) <= tool_args(r.tool)


# ── R1: 입력창과 카드가 아는 기능을 맞춘다(2026-12-02) ─────────
def test_not_ready_list_comes_from_waiting_cards():
    """규칙 11의 '준비 중' 목록 = 카탈로그의 대기 카드. 카드로 되는 기능(비교·성적표·보고)은 준비 중이라고 하지 않는다."""
    from app.prompt import SYSTEM

    rule11 = next(line for line in SYSTEM.splitlines() if line.startswith("11."))
    waiting = C.waiting_titles(CAT)
    assert waiting and all(w in rule11 for w in waiting)
    head = rule11.split("을 물으면")[0]  # 준비 중 목록 부분
    for ready in ("비교", "성적표", "리포트", "초과 횟수"):
        assert ready not in head, ready


def test_request_form_can_open_every_card_only_feature():
    from app.tools.llm_schema import build_tools
    from app.tools.plan_call import HANDLERS

    spec = next(t["toolSpec"] for t in build_tools() if t["toolSpec"]["name"] == "request_form")
    enum = set(spec["inputSchema"]["json"]["properties"]["card"]["enum"])
    only = {c["id"] for c in C.form_only_cards(CAT, set(HANDLERS))}
    assert {"compare", "overnight", "exceed", "month_card", "report", "complaint", "signal"} <= only <= enum
    assert all(i in spec["description"] for i in only)  # 모델이 어떤 기능인지 알 수 있게 설명에 id·제목이 있다
