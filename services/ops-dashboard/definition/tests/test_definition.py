"""정의 JSON의 안쪽 참조 검사 (Quick에 올리기 전에 잡을 수 있는 실수)."""
import re

import build

DEF = build.definition()
CALC = {(ds, name) for ds, name, _ in build.CALCS}


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def test_every_column_exists_in_its_dataset_or_is_a_calc():
    for node in _walk(DEF["Sheets"]):
        if "DataSetIdentifier" in node and "ColumnName" in node:
            ds, col = node["DataSetIdentifier"], node["ColumnName"]
            assert ds in build.DATASETS, ds
            assert col in build.DATASETS[ds][1] or (ds, col) in CALC, f"{ds}.{col}"


def test_calc_expressions_use_existing_columns():
    for ds, name, expr in build.CALCS:
        for col in re.findall(r"\{(\w+)\}", expr):
            assert col in build.DATASETS[ds][1], f"{name}: {ds}.{col}"


def test_ids_unique_and_ids_use_allowed_characters():
    vids = [build.visual_id(v) for s in DEF["Sheets"] for v in s["Visuals"]]
    fids = [n["FieldId"] for n in _walk(DEF["Sheets"]) if "FieldId" in n and "Column" in n]
    assert len(vids) == len(set(vids))
    assert len(fids) == len(set(fids))
    for i in vids + fids:
        assert re.fullmatch(r"[A-Za-z0-9-]{1,512}", i), i


def test_sort_and_label_refer_to_fields_of_the_same_visual():
    for s in DEF["Sheets"]:
        for v in s["Visuals"]:
            body = next(iter(v.values()))
            own = {n["FieldId"] for n in _walk(body) if "FieldId" in n and "Column" in n}
            for n in _walk(body):
                if "FieldSort" in n:
                    assert n["FieldSort"]["FieldId"] in own
                if "CustomLabel" in n and "FieldId" in n:  # 기준선 글자(CustomLabelConfiguration)는 제외
                    assert n["FieldId"] in own, n


def test_layout_fits_grid_and_covers_every_visual():
    for s in DEF["Sheets"]:
        els = s["Layouts"][0]["Configuration"]["GridLayout"]["Elements"]
        ids = {e["ElementId"] for e in els}
        assert {build.visual_id(v) for v in s["Visuals"]} <= ids
        for e in els:
            assert e["ColumnIndex"] + e["ColumnSpan"] <= build.GRID_COLUMNS, e
            assert 1 <= e["RowSpan"] <= 21, e


def test_aggregated_calcs_are_not_reaggregated():
    for n in _walk(DEF["Sheets"]):
        if "NumericalMeasureField" in n:
            f = n["NumericalMeasureField"]
            assert ("AggregationFunction" in f) == (f["Column"]["ColumnName"] not in build.AGGREGATED_CALCS)


def test_sheets_are_in_role_order_a_to_e():
    # B는 수집 + 연기 라이브(R16) 두 탭
    assert [s["SheetId"] for s in DEF["Sheets"]] == ["a", "b", "bs", "c", "d", "e"]
    assert [s["Name"] for s in DEF["Sheets"]][1:3] == ["B · 수집", "B · 연기 라이브"]


def test_smoke_live_tab_has_one_kpi_broadcast_efficiency():
    bs = next(s for s in DEF["Sheets"] if s["SheetId"] == "bs")
    kpis = [v["KPIVisual"] for v in bs["Visuals"] if "KPIVisual" in v]
    assert len(kpis) == 1 and kpis[0]["Title"]["FormatText"]["PlainText"] == "송출 효율"
    assert build.CALC_EXPR["broadcast_eff"] == "sum({watched_broadcast_s}) / nullIf(sum({broadcast_s}), 0)"


def test_no_kpi_conditional_formatting():
    # Quick은 값만 있는 KPI의 비교 조건 색을 거부하고 대부분 이유 없는 INTERNAL_FAILURE로 실패한다(research R14)
    for s in DEF["Sheets"]:
        for v in s["Visuals"]:
            assert "ConditionalFormatting" not in v.get("KPIVisual", {})


def test_count_fields_use_string_columns():
    # Quick은 개수 세기(CategoricalMeasureField)를 STRING 칸에만 허용한다(2026-12-04 배포 오류 COLUMN_TYPE_INCOMPATIBLE)
    for n in _walk(DEF["Sheets"]):
        if "CategoricalMeasureField" in n:
            col = n["CategoricalMeasureField"]["Column"]
            assert build.DATASETS[col["DataSetIdentifier"]][1][col["ColumnName"]] == "STRING", col


def test_model_filters_split_classification_and_regression():
    """E 탭: 분류 시각화는 분류 슬롯·분류 모델 드롭다운만, 회귀 표는 회귀 슬롯·회귀 모델 드롭다운만 받는다(#106 E 리뷰).
    커버리지·사례는 다른 데이터셋이라 어느 필터에도 걸리지 않는다."""
    d = build.definition()
    scope = {g["FilterGroupId"]: set(g["ScopeConfiguration"]["SelectedSheets"]["SheetVisualScopingConfigurations"][0]
                                     ["VisualIds"]) for g in d["FilterGroups"]}
    clf = {"e-summary", "e-runs", "e-trend", "e-k-rec-nox", "e-k-pre-sox", "e-k-fp-nox"}
    assert clf <= scope["e-clf-slots-group"] == scope["e-clf-model-group"]
    assert scope["e-reg-slots-group"] == scope["e-reg-model-group"] == {"e-reg"}
    assert not {"e-coverage", "e-cases", "e-k-cov-nox", "e-k-all-nox", "e-reg"} & scope["e-clf-model-group"]
    fixed = {g["FilterGroupId"]: g["Filters"][0]["CategoryFilter"]["Configuration"]["FilterListConfiguration"]
             ["CategoryValues"] for g in d["FilterGroups"] if g["FilterGroupId"].endswith("slots-group")}
    assert fixed == {"e-clf-slots-group": ["nox_clf", "sox_clf"],
                     "e-reg-slots-group": ["nox_delta_reg", "nox_reg", "sox_delta_reg", "sox_reg"]}
    e_sheet = next(s for s in d["Sheets"] if s["SheetId"] == "e")
    assert [c["Dropdown"]["SourceFilterId"] for c in e_sheet["FilterControls"]] == ["e-clf-model-filter",
                                                                                   "e-reg-model-filter"]
    # 드롭다운 = 운영 모델(이름 뒤 괄호로 뜻) + 지난 모델 한 항목. 기본 선택은 운영 모델만 — 지난 모델은 KPI에 섞이지 않고,
    # 고르면 비교용으로 보인다(기록은 지우지 않는다)
    # 목록은 데이터에서 읽는다(목록 고정 SelectableValues는 Quick이 이 필터에 거부, 2026-12-07 배포 오류)
    assert all("SelectableValues" not in c["Dropdown"] for c in e_sheet["FilterControls"])
    operating = [["N5.2-C (NOx 분류 · 60분 안 90% 진입)", "S8.1-C (SOx 분류 · 국내 학습 · 60분 안 90% 진입)"],
                 ["N6.2-R (NOx 회귀 · 변화량 방식 60분 뒤 비율)", "S6.3-R (SOx 회귀 · 직접 방식 60분 뒤 비율)"]]
    defaults = {g["FilterGroupId"]: g["Filters"][0]["CategoryFilter"]["Configuration"]["FilterListConfiguration"]
                ["CategoryValues"] for g in d["FilterGroups"] if g["FilterGroupId"].endswith("model-group")}
    assert defaults == {"e-clf-model-group": operating[0], "e-reg-model-group": operating[1]}
    assert build.CALC_EXPR["clf_model"].endswith(f"right({{slot}}, 4) = '_clf', '{build.PAST_CLF}', '')")
    # 바로 전 운영 모델(S5.1-C)은 따로 고를 수 있지만 기본 선택에는 없다
    assert "{model_id} = 'S5.1-C', 'S5.1-C (SOx 분류 · 대만 학습 · 12-11까지 운영, 비교용)'" in build.CALC_EXPR["clf_model"]
    assert all("S5.1-C" not in v for v in defaults["e-clf-model-group"])


def test_time_axis_charts_go_old_left_to_new_right():
    # 날짜 축 그래프는 모두 왼쪽(과거) → 오른쪽(최신). Quick 기본(값 크기순)이면 그래프마다 방향이 달랐다
    n = 0
    for s in DEF["Sheets"]:
        for v in s["Visuals"]:
            kind, body = next(iter(v.items()))
            if kind not in ("BarChartVisual", "LineChartVisual"):
                continue
            cfg = body["ChartConfiguration"]
            wells = next(iter(cfg["FieldWells"].values()))
            cat = wells["Category"][0]
            if "DateDimensionField" in cat:
                n += 1
                fid = cat["DateDimensionField"]["FieldId"]
                assert cfg["SortConfiguration"]["CategorySort"] == [{"FieldSort": {"FieldId": fid, "Direction": "ASC"}}]
    assert n >= 8


def test_every_tab_header_says_where_data_comes_from_and_when():
    for s in DEF["Sheets"]:
        assert "<b>데이터·갱신</b>" in s["TextBoxes"][0]["Content"]
