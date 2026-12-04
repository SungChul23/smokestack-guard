"""Issue #98: 신뢰할 수 있는 단일 joblib 아티팩트용 SageMaker 추론 구현.

NOx 완전 이력과 승인된 SOx 부분 이력을 분리한다. AWS 호출/학습 없음.
"""
import json
import math
import os
import re
from importlib.metadata import version
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

FEATURE_COLUMNS = (
    "ratio_pct", "headroom_pct", "ratio_lag_30m", "ratio_lag_60m",
    "ratio_lag_90m", "ratio_lag_120m", "ratio_lag_150m", "ratio_diff_30m",
    "ratio_diff_60m", "ratio_acceleration", "ratio_rolling_mean_1h",
    "ratio_rolling_mean_3h", "ratio_rolling_std_3h", "ratio_rolling_max_3h",
    "ratio_range_3h", "ratio_slope_3h", "rise_count_3h", "hour_sin",
    "hour_cos", "month_sin", "month_cos", "day_of_week",
)


def _json(raw):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError("중복 JSON 필드")
            result[key] = value
        return result
    def invalid(value):
        raise ValueError("JSON NaN/Infinity는 허용하지 않습니다")
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)


def _threshold(metadata, metrics):
    candidates = [metadata.get("classification_threshold"),
                  metadata.get("validation_points", {}).get("f2"),
                  metrics.get("validation", {}).get("threshold"),
                  metrics.get("validation", {}).get("all", {}).get("threshold")]
    values = [v for v in candidates if v is not None]
    if not values:
        raise ValueError("Validation 확정 임계값이 없습니다")
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not math.isfinite(v) or not 0 <= v <= 1 for v in values):
        raise ValueError("유효하지 않은 임계값")
    if any(v != values[0] for v in values[1:]):
        raise ValueError("metadata/metrics 임계값 불일치")
    return float(values[0])


BASE_FEATURES = ("ratio_pct", "headroom_pct", "ratio_lag_30m", "ratio_diff_30m",
                 "ratio_rolling_mean_1h", "hour_sin", "hour_cos", "month_sin", "month_cos", "day_of_week")
ROLLING_FEATURES = ("ratio_rolling_mean_3h", "ratio_rolling_std_3h", "ratio_rolling_max_3h",
                    "ratio_range_3h", "ratio_slope_3h", "rise_count_3h")


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _validate_history(row, at, values):
    """SOx 부분 이력 증빙: 현재부터 과거 150분의 정확한 6슬롯. 미래 입력 금지."""
    history = row.get("history")
    if not isinstance(history, list) or len(history) != 6:
        raise ValueError("SOx 부분 이력에는 현재→과거 6슬롯 history 증빙이 필요합니다")
    expected_fields = {"as_of", "ratio_pct", "measure_value", "standard_value", "status", "unit"}
    standard = None
    missing = []
    for i, obs in enumerate(history):
        if obs is None:
            if i < 2:
                raise ValueError("현재와 정확히 30분 전 관측은 필수입니다")
            missing.append(i)
            continue
        if not isinstance(obs, dict) or set(obs) != expected_fields:
            raise ValueError("history 필드 불일치")
        if not isinstance(obs["as_of"], str):
            raise ValueError("history 시각 오류")
        clock = pd.Timestamp(obs["as_of"])
        if pd.isna(clock) or clock.tzinfo is None or clock != at - pd.Timedelta(minutes=30*i):
            raise ValueError("history는 미래 없는 정확한 과거 슬롯이어야 합니다")
        if (obs["status"] != "ok" or obs["unit"] != "ppm"
            or not all(_finite(obs[c]) for c in ("ratio_pct", "measure_value", "standard_value"))
            or obs["standard_value"] <= 0):
            raise ValueError("history 품질/단위/기준치 오류; 불명확한 행은 허용하지 않습니다")
        if standard is None:
            standard = obs["standard_value"]
        elif standard != obs["standard_value"]:
            raise ValueError("과거 150분 내 기준치 변경")
        col = "ratio_pct" if i == 0 else f"ratio_lag_{30*i}m"
        if values[col] != obs["ratio_pct"]:
            raise ValueError("history와 저장 Feature 불일치")
    if not missing:
        raise ValueError("부분 이력은 실제 누락된 과거 슬롯이 있어야 합니다")
    # 관측이 없던 lag는 null 그대로여야 한다. 임의 생성/보간을 거부한다.
    for i in missing:
        if values[f"ratio_lag_{30*i}m"] is not None:
            raise ValueError("누락된 과거 슬롯의 lag 값이 채워져 있습니다")
    for col in BASE_FEATURES:
        if not _finite(values[col]):
            raise ValueError("부분 이력 최소 Feature 누락")
    for col, value in values.items():
        if value is not None:
            continue
        if col.startswith("ratio_lag_") and int(col[10:-1]) // 30 in missing:
            continue
        if col in ("ratio_diff_60m", "ratio_acceleration") and 2 in missing:
            continue
        if col in ROLLING_FEATURES:
            continue
        raise ValueError("과거 슬롯 누락으로 설명되지 않는 결측 Feature")


def _is_catboost(estimator):
    return type(estimator).__module__.split(".")[0] == "catboost"


def _is_lightgbm(estimator):
    return type(estimator).__module__.split(".")[0] == "lightgbm"


# 2026-12-04 A 추가(E 요청): metadata.prediction_transform. 변화량 회귀(N6.2-R·S6.2-R)는 학습 목표가
# label_ratio_60m - ratio_pct라서 모델 출력 + 현재 ratio_pct = 60분 뒤 비율이다. 직접 회귀·분류는 identity.
_TRANSFORMS = ("identity", "add_feature")


def _prediction_transform(metadata, task):
    spec = metadata.get("prediction_transform") or {"type": "identity"}
    if not isinstance(spec, dict) or spec.get("type") not in _TRANSFORMS:
        raise ValueError("미지원 prediction_transform")
    if spec["type"] == "add_feature":
        if task != "regression" or spec.get("feature") not in FEATURE_COLUMNS:
            raise ValueError("add_feature는 회귀에서 Feature 하나를 더할 때만 쓴다")
    contract = metadata.get("output_contract")
    if task == "regression" and contract is not None and contract.get("field") != "pred_ratio_60m":
        raise ValueError("회귀 출력 계약(field) 불일치")
    return spec


def _partial_history_supported(metadata, model, pollutant, task):
    """SOx 분류의 부분 이력(현재·30분 전 필수, 60~150분 전 결측과 그 파생 Feature NaN 허용, 보간·0 대체 없음).

    옛 표시: candidate = partial-history-tw-v2 (XGBoost, S3-C).
    2026-12-04 A 추가(E 확인): inference_contract.history = sox-partial-v2 (CatBoost, S5.1-C). 입력 정책은 같고
    결측 처리는 각 라이브러리 내부 방식이다.
    """
    if pollutant != "sox" or task != "classification":
        return False
    if metadata.get("candidate") == "partial-history-tw-v2" and callable(getattr(model, "get_booster", None)):
        return True
    contract = metadata.get("inference_contract") or {}
    return isinstance(contract, dict) and contract.get("history") == "sox-partial-v2"


def _catboost_loss(estimator):
    return str(estimator.get_all_params().get("loss_function", "")).split(":")[0]


def _shap_top3(x, model):
    """트리 모델 SHAP을 배치 계산(XGBoost TreeSHAP · CatBoost ShapValues). bias 제외 절댓값 상위 3개, 원 부호 유지.

    두 라이브러리 모두 [피처 22개 기여도 …, 출발점] 모양을 돌려주므로 순위·응답 모양은 같다.
    """
    estimator = model["model"]
    if _is_catboost(estimator):
        # 2026-12-02 A 추가(E 확인 필요): N5.1-C(CatBoostClassifier) 서빙. 분류(Logloss)는 log-odds 단위.
        from catboost import Pool
        contributions = np.asarray(estimator.get_feature_importance(
            data=Pool(x, feature_names=list(FEATURE_COLUMNS)), type="ShapValues"))
        if contributions.shape != (len(x), len(FEATURE_COLUMNS)+1) or not np.isfinite(contributions).all():
            raise ValueError("CatBoost SHAP 출력 형태/유한값 오류")
        loss = _catboost_loss(estimator)
        if model["task"] == "classification" and loss != "Logloss":
            raise ValueError("분류 SHAP 단위가 확인되지 않은 loss_function")
        scale = "log_odds" if model["task"] == "classification" else (
            "ratio_pct" if loss in ("RMSE", "MAE", "Huber") else "raw_margin")
    elif _is_lightgbm(estimator):
        # 2026-12-04 A 추가: LightGBM(N6.2-R·S6.2-R 변화량 회귀) TreeSHAP. 마지막 칸이 출발점.
        # 변화량 모델의 기여도는 변화량(%p) 단위이고, 출발점·raw_margin도 변화량이다(ratio_pct를 더하기 전).
        contributions = np.asarray(estimator.booster_.predict(x, pred_contrib=True))
        if contributions.shape != (len(x), len(FEATURE_COLUMNS)+1) or not np.isfinite(contributions).all():
            raise ValueError("LightGBM SHAP 출력 형태/유한값 오류")
        if model["task"] != "regression":
            raise ValueError("LightGBM은 회귀만 승인")
        scale = "delta_pct" if model["transform"]["type"] == "add_feature" else "ratio_pct"
    elif callable(getattr(estimator, "get_booster", None)):
        import xgboost as xgb
        booster = estimator.get_booster()
        config = json.loads(booster.save_config())
        objective = config["learner"]["objective"]["name"]
        matrix = xgb.DMatrix(x, feature_names=list(FEATURE_COLUMNS), missing=np.nan)
        contributions = np.asarray(booster.predict(matrix, pred_contribs=True, validate_features=True))
        if contributions.shape != (len(x), len(FEATURE_COLUMNS)+1) or not np.isfinite(contributions).all():
            raise ValueError("XGBoost SHAP 출력 형태/유한값 오류")
        if model["task"] == "classification" and objective != "binary:logistic":
            raise ValueError("분류 SHAP 단위가 확인되지 않은 objective")
        scale = "log_odds" if model["task"] == "classification" else "raw_margin"
        if objective in ("reg:squarederror", "reg:absoluteerror", "reg:pseudohubererror"):
            scale = "ratio_pct"
    else:
        return None  # RF 등은 SHAP 구현 선택 전이며 값을 만들어 넣지 않는다.
    units = {c: "%" for c in FEATURE_COLUMNS if c == "ratio_pct" or c.startswith("ratio_lag_") or "mean" in c or "max" in c}
    units.update({c: "%p" for c in ("headroom_pct", "ratio_diff_30m", "ratio_diff_60m", "ratio_acceleration", "ratio_rolling_std_3h", "ratio_range_3h")})
    units.update({c: "dimensionless" for c in ("hour_sin", "hour_cos", "month_sin", "month_cos")})
    units.update(rise_count_3h="count", day_of_week="weekday_index", ratio_slope_3h="feature_native")
    result = []
    for i, row in enumerate(contributions):
        ranked = np.argsort(-np.abs(row[:-1]), kind="stable")[:3]
        result.append({"status": "available", "contribution_unit": scale,
                       "base_value": float(row[-1]), "raw_margin": float(row.sum()),
                       "top3": [{"feature": FEATURE_COLUMNS[j],
                                 "value": None if pd.isna(x.iloc[i, j]) else float(x.iloc[i, j]),
                                 "value_unit": units[FEATURE_COLUMNS[j]],
                                 "contribution": float(row[j])} for j in ranked]})
    return result


def model_fn(model_dir):
    """압축 해제된 경로에서 유일한 3개 파일 묶음을 로딩한다. tar 변경 없음."""
    root = Path(model_dir).resolve()
    models = list(root.rglob("model.joblib"))
    if len(models) != 1:
        raise ValueError("model.joblib은 디렉터리 내 정확히 하나여야 합니다")
    folder = models[0].parent
    paths = [folder / name for name in ("model.joblib", "metadata.json", "metrics.json")]
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(f"필수 아티팩트 누락: {path.name}")
        if not path.resolve().is_relative_to(root):
            raise ValueError("아티팩트 경로가 모델 디렉터리 밖입니다")
    metadata, metrics = [_json(p.read_text(encoding="utf-8")) for p in paths[1:]]
    if not isinstance(metadata, dict) or not isinstance(metrics, dict):
        raise ValueError("metadata/metrics는 JSON 객체여야 합니다")
    model_id = metadata.get("model_id")
    if not isinstance(model_id, str) or not re.fullmatch(r"(?:[NS][0-9]+(?:[.][0-9]+)*-[CR]|R[NS][0-9]+)", model_id):
        raise ValueError("미확인 모델 ID")
    expected = os.environ.get("EXPECTED_MODEL_ID")
    if expected and expected != model_id:
        raise ValueError("배포 모델 ID 불일치")
    if tuple(metadata.get("feature_columns", ())) != FEATURE_COLUMNS:
        raise ValueError("metadata Feature 22개/순서 불일치")
    task = "classification" if model_id.endswith("-C") else "regression"
    declared_task = metadata.get("task")
    if declared_task is not None and declared_task != task:
        raise ValueError("모델 ID/task 불일치")
    pollutant = "nox" if model_id.startswith(("N", "RN")) else "sox"
    if metadata.get("pollutant", pollutant) != pollutant:
        raise ValueError("모델 ID/물질 불일치")
    threshold = _threshold(metadata, metrics) if task == "classification" else None
    saved_version = metadata.get("xgboost_version")
    if saved_version and version("xgboost") != saved_version:
        raise ValueError("학습/서빙 XGBoost 버전 불일치")
    for key, expected_value in (("feature_version", "v1"), ("label_version", "v1"),
                                ("quality_policy_version", "v2")):
        if key in metadata and metadata[key] != expected_value:
            raise ValueError(f"미지원 데이터 계약 버전: {key}")
    # joblib은 코드 실행이 가능한 형식이므로 배포자가 신뢰한 아티팩트만 사용한다.
    model = joblib.load(paths[0])
    transform = _prediction_transform(metadata, task)
    if _is_lightgbm(model):
        # 2026-12-04 A 추가(E 요청): LightGBM 회귀. 학습·서빙 버전(metadata lightgbm_version)이 같아야 한다.
        saved_lightgbm = metadata.get("lightgbm_version")
        if not saved_lightgbm or version("lightgbm") != saved_lightgbm:
            raise ValueError("학습/서빙 LightGBM 버전 불일치")
        if getattr(model, "n_features_in_", None) != len(FEATURE_COLUMNS):
            raise ValueError("모델 Feature 수 불일치")
        if tuple(model.booster_.feature_name()) != FEATURE_COLUMNS:
            raise ValueError("LightGBM 내부 Feature 순서 불일치")
        if task != "regression":
            raise ValueError("LightGBM은 회귀만 승인")
    elif _is_catboost(model):
        # 2026-12-02 A 추가(E 확인 필요): CatBoost는 sklearn 속성(n_features_in_·feature_names_in_)을 채우지 않고
        # feature_names_에 순서를 둔다. 학습 버전(metadata catboost_version)과 서빙 버전이 같아야 한다.
        saved_catboost = metadata.get("catboost_version")
        if not saved_catboost or version("catboost") != saved_catboost:
            raise ValueError("학습/서빙 CatBoost 버전 불일치")
        if tuple(getattr(model, "feature_names_", None) or ()) != FEATURE_COLUMNS:
            raise ValueError("CatBoost 내부 Feature 순서를 확인할 수 없거나 불일치")
        if task == "classification" and _catboost_loss(model) != "Logloss":
            raise ValueError("미지원 이진 분류 loss_function")
    else:
        if getattr(model, "n_features_in_", None) != len(FEATURE_COLUMNS):
            raise ValueError("모델 Feature 수 불일치")
        names = getattr(model, "feature_names_in_", None)
        if names is None or tuple(names) != FEATURE_COLUMNS:
            raise ValueError("모델 내부 Feature 순서를 확인할 수 없거나 불일치")
    if task == "classification":
        if not callable(getattr(model, "predict_proba", None)) or set(model.classes_) != {0, 1}:
            raise ValueError("이진 분류 모델 계약 불일치")
    elif not callable(getattr(model, "predict", None)) or callable(getattr(model, "predict_proba", None)):
        raise ValueError("회귀 모델 계약 불일치")
    if callable(getattr(model, "get_booster", None)):
        if version("xgboost") != "3.4.1":
            raise ValueError("승인된 XGBoost 3.4.1 서빙 환경이 필요합니다")
        booster = model.get_booster()
        if tuple(booster.feature_names or ()) != FEATURE_COLUMNS:
            raise ValueError("XGBoost 내부 Feature 순서 불일치")
        objective = json.loads(booster.save_config())["learner"]["objective"]["name"]
        if task == "classification" and objective != "binary:logistic":
            raise ValueError("미지원 이진 분류 objective")
    return dict(model=model, metadata=metadata, metrics=metrics, model_id=model_id,
                model_version=metadata.get("model_version"), task=task,
                pollutant=pollutant, threshold=threshold, transform=transform,
                partial_history_supported=_partial_history_supported(metadata, model, pollutant, task))


def input_fn(request_body, request_content_type):
    """rows 식별자·Feature·추론 적격성 검증. SOx 부분 이력은 과거 증빙 필요.

    as_of는 offset을 명시한 00/30분 관측 시각. Label/적격성/출처는 Feature에 넣지 않는다.
    """
    if request_content_type.split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError("Content-Type은 application/json이어야 합니다")
    obj = _json(request_body)
    if not isinstance(obj, dict) or not set(obj).issubset({"model_id", "rows"}):
        raise ValueError("요청 필드 불일치")
    if "model_id" in obj and (not isinstance(obj["model_id"], str) or not obj["model_id"]):
        raise ValueError("model_id 오류")
    rows = obj.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("rows는 비어 있지 않은 배열이어야 합니다")
    identifiers, features, seen, partial_rows = [], [], set(), []
    for row in rows:
        if (not isinstance(row, dict) or not {"stack_key", "item", "as_of", "features", "feature_valid", "inference_eligible"}.issubset(row)
            or not set(row).issubset({"stack_key", "item", "as_of", "features", "feature_valid", "inference_eligible", "history"})):
            raise ValueError("행 필드 불일치")
        if not isinstance(row["stack_key"], str) or not row["stack_key"].strip() or row["item"] not in ("nox", "sox"):
            raise ValueError("굴뚝/물질 오류")
        if not isinstance(row["as_of"], str):
            raise ValueError("as_of는 offset 포함 ISO 문자열이어야 합니다")
        at = pd.Timestamp(row["as_of"])
        if pd.isna(at) or at.tzinfo is None or at.minute not in (0, 30) or at.second or at.microsecond or at.nanosecond:
            raise ValueError("as_of는 시간대 포함 정확한 30분 슬롯이어야 합니다")
        key = (row["stack_key"], row["item"], at)
        if key in seen:
            raise ValueError("중복 관측 키")
        seen.add(key)
        values = row["features"]
        if not isinstance(values, dict) or set(values) != set(FEATURE_COLUMNS):
            raise ValueError("Feature 22개 누락/추가")
        if any(v is not None and not _finite(v) for v in values.values()):
            raise ValueError("Feature는 유한한 숫자 또는 승인된 누락 슬롯의 null만 허용합니다")
        if type(row["feature_valid"]) is not bool or type(row["inference_eligible"]) is not bool:
            raise ValueError("적격성 플래그는 bool이어야 합니다")
        partial = not row["feature_valid"]
        if partial:
            if row["item"] != "sox" or row["inference_eligible"]:
                raise ValueError("부분 이력은 SOx에만 허용; PR #61의 완전 이력 적격성과 분리")
            _validate_history(row, at, values)
            if values["ratio_pct"] >= 90:
                raise ValueError("부분 이력 현재 ratio_pct는 90% 미만이어야 합니다")
        elif not row["inference_eligible"] or any(v is None for v in values.values()):
            raise ValueError("완전 이력은 feature_valid/inference_eligible=True 및 22개 유한값 필수")
        identifiers.append({k: row[k] for k in ("stack_key", "item", "as_of")})
        features.append([np.nan if values[c] is None else values[c] for c in FEATURE_COLUMNS])
        partial_rows.append(partial)
    return {"X": pd.DataFrame(features, columns=FEATURE_COLUMNS),
            "rows": identifiers, "model_id": obj.get("model_id"), "partial_rows": partial_rows}


def predict_fn(input_data, model):
    """모델 저장 순서로 입력을 검증하고 확률 또는 60분 후 비율을 반환한다."""
    x, rows = input_data["X"], input_data["rows"]
    if input_data.get("model_id") not in (None, model["model_id"]):
        raise ValueError("요청/배포 모델 ID 불일치")
    if tuple(x.columns) != FEATURE_COLUMNS or x.empty or len(rows) != len(x):
        raise ValueError("X/식별자/Feature 순서 불일치")
    numeric = x.to_numpy(dtype=float)
    if np.isinf(numeric).any():
        raise ValueError("Feature Inf 금지")
    partial = np.asarray(input_data["partial_rows"], dtype=bool)
    if partial.shape != (len(x),):
        raise ValueError("부분 이력 행 대응 오류")
    if (partial.any() and not model["partial_history_supported"]) or np.isnan(numeric[~partial]).any():
        raise ValueError("이 모델은 해당 결측/부분 이력 계약을 지원하지 않습니다")
    if model["task"] == "classification" and x["ratio_pct"].ge(90).any():
        raise ValueError("분류는 현재 90% 미만에서 미래 진입을 예측합니다")
    if any(row["item"] != model["pollutant"] for row in rows):
        raise ValueError("모델과 다른 물질 요청")
    if model["task"] == "classification":
        classes = list(model["model"].classes_)
        probability = np.asarray(model["model"].predict_proba(x))
        if probability.shape != (len(x), 2) or not np.isfinite(probability).all() or ((probability < 0) | (probability > 1)).any():
            raise ValueError("분류 확률 출력 오류")
        values = probability[:, classes.index(1)]
    else:
        values = np.asarray(model["model"].predict(x), dtype=float)
        if values.shape != (len(x),) or not np.isfinite(values).all():
            raise ValueError("회귀 출력 오류")
        if model["transform"]["type"] == "add_feature":  # 변화량 + 현재 값 = 60분 뒤 비율
            values = values + x[model["transform"]["feature"]].to_numpy(dtype=float)
    explanations = _shap_top3(x, model)
    result = []
    for i, (row, value) in enumerate(zip(rows, values)):
        prediction = dict(row, model_id=model["model_id"], model_version=model["model_version"])
        if model["task"] == "classification":
            prediction.update(entry_prob_60m=float(value), entry_pred_60m=int(value >= model["threshold"]), threshold=model["threshold"])
        else:
            prediction["pred_ratio_60m"] = float(value)
        prediction["history_cohort"] = "partial" if partial[i] else "complete"
        prediction["shap"] = (explanations[i] if explanations is not None else
                              {"status": "unsupported_model", "top3": [],
                               "reason": "XGBoost·CatBoost·LightGBM 이외 모델의 SHAP 구현은 미확정"})
        result.append(prediction)
    return {"predictions": result}


def output_fn(prediction, accept):
    if accept.split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError("Accept는 application/json이어야 합니다")
    return json.dumps(prediction, ensure_ascii=False, allow_nan=False)
