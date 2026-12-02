"""화면 선택 대상 세트(15문항, 12-02). 프롬프트 규칙 3의 대상 정하는 순서를 잰다.

기존 cases.py의 case()는 화면 선택을 지우므로(selected=None) 규칙 3은 그동안 측정되지 않았다. 이 세트는 서버와 같은
[화면에서 선택한 대상] 줄을 넣는다(서버 selected_label 모양: '<사업장> 굴뚝 <번호>', 새로 고르면 '· 직전 질문 뒤에 새로 고름').

규칙 3 순서: (1) 이름·범위 > (2) 이·여기 → 선택 > (3) 새로 고름 → 새 선택 > (4) 이어지는 질문 → 직전 대화 > (5) 그 밖 → 선택 > (6) 없음 → 폼.
선택을 쓴 답은 scope=stack_selected 또는 그 이름(stack_named)으로 불러도 정답이다(서버가 같은 굴뚝을 실행한다).
group: sel_basic(선택만) · sel_name(이름이 이김) · sel_prev(직전 대화가 이김) · sel_new(새 선택이 이김) · sel_policy(정책이 갈리는 곳, 정답 여러 개)
"""

from cases import FAV, FORM, NOW, PREV_RANK, PREV_VALUE, T

SEL = "S-OIL온산공장 굴뚝 3"
SEL_NEW = SEL + " · 직전 질문 뒤에 새로 고름"
SEL_NAME = "S-OIL온산공장"
PREV_NAME = "화성그린에너지밸류"

assert NOW  # 같은 기준 시각을 쓴다


def mk(id, group, q, ok, sel=None, fav=None, prev=None, forbid=None):
    return {"id": id, "group": group, "q": q, "ctx": {"selected": sel, "favorites": fav or [], "prev": prev}, "ok": ok, "forbid": forbid or {}, "no_text": []}


def on_sel(tool, **args):
    """화면 선택 대상으로 부른 답(선택 scope 또는 그 이름)."""
    return [T(tool, scope="stack_selected", **args), T(tool, scope="stack_named", name=SEL_NAME, **args)]


def on_prev(tool, **args):
    return [T(tool, scope="stack_named", name=PREV_NAME, **args)]


NOT_SEL = {"args": {"scope": ["stack_selected", "site_selected"]}}
NOT_PREV = {"args": {"name": [PREV_NAME, "화성그린에너지밸류 1번 굴뚝", "화성그린에너지밸류 굴뚝 1"]}}

SELECTION = [
    # ── 선택만 있음 ──
    mk("Y01", "sel_basic", "지금 NOx 값", on_sel("value", pollutant="nox", period="latest"), sel=SEL),
    mk("Y02", "sel_basic", "이 굴뚝 어제 평균", on_sel("value", period="yesterday", measure="mean"), sel=SEL),
    mk("Y03", "sel_basic", "여기 사업장 굴뚝들 보여줘", [T("site_view", scope="site_selected"), T("site_view", scope="site_named", name=SEL_NAME)], sel=SEL),
    mk("Y04", "sel_basic", "지금 값", [FORM], sel=None),  # (6) 선택 없음 → 폼
    # ── 이름·범위가 이김 ──
    mk("Y05", "sel_name", "대왕페이퍼 1번 굴뚝 지금 값", [T("value", scope="stack_named", name="대왕페이퍼", period="latest")], sel=SEL, forbid=NOT_SEL),
    mk("Y06", "sel_name", "어제 NOx 제일 높은 곳", [T("rank", scope="national", pollutant="nox", period="yesterday", direction="high")], sel=SEL, forbid=NOT_SEL),
    mk("Y07", "sel_name", "내 사업장 중에 초과한 데 있어?", [T("attention", scope="favorites", condition="exceed")], sel=SEL, fav=FAV, forbid=NOT_SEL),
    # ── 직전 대화가 이김(선택은 그대로) ──
    mk("Y08", "sel_prev", "그럼 SOx는?", on_prev("value", pollutant="sox"), sel=SEL, prev=PREV_VALUE, forbid=NOT_SEL),
    mk("Y09", "sel_prev", "어제는?", on_prev("value", pollutant="nox", period="yesterday"), sel=SEL, prev=PREV_VALUE, forbid=NOT_SEL),
    # ── '이 굴뚝'은 직전 대화가 있어도 선택 ──
    mk("Y10", "sel_basic", "이 굴뚝 지금 값", on_sel("value", period="latest"), sel=SEL, prev=PREV_VALUE, forbid=NOT_PREV),
    # ── 새로 고름이 이김 ──
    mk("Y11", "sel_new", "그럼 SOx는?", on_sel("value", pollutant="sox"), sel=SEL_NEW, prev=PREV_VALUE, forbid=NOT_PREV),
    mk("Y12", "sel_new", "어제는?", on_sel("value", period="yesterday"), sel=SEL_NEW, prev=PREV_VALUE, forbid=NOT_PREV),
    # ── 정책이 갈리는 곳(정답 여러 개, 어느 쪽을 고르는지 기록용) ──
    mk("Y13", "sel_policy", "아까 그 굴뚝 24시간 추이", [*on_prev("trend", period="h24"), FORM], sel=SEL_NEW, prev=PREV_VALUE),  # '아까 그 굴뚝'은 직전을 가리키지만 (3)이 (4)보다 앞
    mk("Y14", "sel_policy", "1위 굴뚝 지금 값은?", [T("value", scope="stack_named", name="대왕페이퍼", period="latest")], sel=SEL_NEW, prev=PREV_RANK, forbid=NOT_SEL),  # '1위'는 직전 결과의 이름이다
    mk("Y15", "sel_policy", "허용기준까지 얼마나 남았어?", [*on_sel("margin"), *on_prev("margin"), FORM], sel=SEL, prev=PREV_VALUE),
]

assert len(SELECTION) == 15 and len({c["id"] for c in SELECTION}) == 15
