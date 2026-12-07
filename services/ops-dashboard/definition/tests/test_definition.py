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
    assert [s["SheetId"] for s in DEF["Sheets"]] == ["a", "b", "c", "d", "e"]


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


def test_model_filter_scopes_only_score_visuals():
    """E 탭 모델 필터는 채점(score) 데이터셋 시각화에만 걸린다. 커버리지·사례는 다른 데이터셋이라 빠진다(#106 E 리뷰)."""
    d = build.definition()
    (group,) = d["FilterGroups"]
    ids = group["ScopeConfiguration"]["SelectedSheets"]["SheetVisualScopingConfigurations"][0]["VisualIds"]
    assert {"e-summary", "e-runs", "e-reg", "e-trend", "e-k-rec-nox", "e-k-rec-sox"} <= set(ids)
    assert not {"e-coverage", "e-cases", "e-k-cov-nox", "e-k-all-nox"} & set(ids)
    e_sheet = next(s for s in d["Sheets"] if s["SheetId"] == "e")
    assert e_sheet["FilterControls"][0]["Dropdown"]["SourceFilterId"] == group["Filters"][0]["CategoryFilter"]["FilterId"]
