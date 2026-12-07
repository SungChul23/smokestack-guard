"""V6 회귀 입력과 비교 코호트 검증."""
import hashlib
import json

import numpy as np

from .config import CEMS_INPUT_URI, FEATURE_COLUMNS, MODELS
from .cohorts import BASELINES, check_source_and_periods
from .domestic import config as domestic_config, dataset as domestic
from .taiwan import dataset as taiwan

KEY = ["stack_code", "item_code", "measured_at"]
LABEL = "label_ratio_60m"


def load_data(model_id, input_path):
    pollutant, source, _ = MODELS[model_id]
    if source == "ktms":
        data, meta = domestic.prepare(model_id)
        meta.update(timezone=domestic_config.TIMEZONE,
                    periods_end_exclusive=domestic_config.PERIODS, embargo_minutes=60)
        return data, meta
    if not input_path:
        raise ValueError("대만 CEMS 입력 채널이 필요합니다")
    data, meta = taiwan.prepare_datasets(input_path, "regression", pollutant)
    meta["source_s3_uri"] = CEMS_INPUT_URI
    return data, meta


def _validate_split(split, data, pollutant):
    x, y, rows = data["X"], data["y"], data["rows"]
    if (x.empty or tuple(x.columns) != FEATURE_COLUMNS or not x.index.equals(y.index)
            or not x.index.equals(rows.index) or rows.duplicated(KEY).any()
            or not rows.item_code.eq(pollutant).all()):
        raise ValueError(f"{split}: 평가 코호트, Feature 순서 또는 행 대응 오류")
    if not all(np.isfinite(x[column].to_numpy(dtype=float)).all() for column in FEATURE_COLUMNS) or not np.isfinite(y.to_numpy(dtype=float)).all():
        raise ValueError(f"{split}: 적격 회귀 데이터에 비유한 값이 있습니다")


def _cohort_digest(rows):
    digest = hashlib.sha256()
    columns = [*KEY, LABEL]
    for stack, item, clock, label in rows[columns].itertuples(index=False, name=None):
        line = json.dumps([stack, item, clock.isoformat(), float(label)], ensure_ascii=False, allow_nan=False)
        digest.update((line + "\n").encode("utf-8"))
    return digest.hexdigest()


def check_cohort(datasets, metadata, source, pollutant):
    baseline = BASELINES[pollutant]
    check_source_and_periods(metadata, source, baseline)
    signatures = {}
    for split, data in datasets.items():
        _validate_split(split, data, pollutant)
        count = len(data["y"])
        if count != baseline["rows"][split]:
            raise ValueError(f"{split}: LightGBM 기준 행 수 {baseline['rows'][split]}와 실제 {count} 불일치")
        if split in baseline["evaluation_cohort_sha256"]:
            rows = data["rows"].assign(label_ratio_60m=data["y"].to_numpy(dtype=float),
                                       ratio_pct=data["X"]["ratio_pct"].to_numpy(dtype=float)).sort_values(KEY)
            digest = _cohort_digest(rows)
            expected = baseline["evaluation_cohort_sha256"][split]
            if digest != expected:
                raise ValueError(f"{split}: LightGBM 관측 키·Label SHA256 불일치 ({digest} != {expected})")
            ratio_digest = hashlib.sha256(rows["ratio_pct"].to_numpy(dtype="<f8").tobytes()).hexdigest()
            if ratio_digest != baseline["current_ratio_sha256"][split]:
                raise ValueError(f"{split}: LightGBM 현재 기준대비율 SHA256 불일치")
            signatures[split] = digest
    return signatures


