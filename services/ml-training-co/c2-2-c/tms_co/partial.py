"""S5.1-C 계열의 부분 이력 NaN 규칙을 CO 관측에 적용한다."""
import numpy as np

from .config import FEATURE_COLUMNS

BASE_FEATURES = ("ratio_pct", "headroom_pct", "ratio_lag_30m", "ratio_diff_30m",
                 "ratio_rolling_mean_1h", "hour_sin", "hour_cos", "month_sin", "month_cos",
                 "day_of_week")
THREE_HOUR_FEATURES = ("ratio_rolling_mean_3h", "ratio_rolling_std_3h", "ratio_rolling_max_3h",
                       "ratio_range_3h", "ratio_slope_3h", "rise_count_3h")


def allowed_partial(frame, observed, matched, label_valid):
    features = frame[list(FEATURE_COLUMNS)].to_numpy(dtype=float, na_value=np.nan)
    missing_history = ~observed.all(axis=1)
    required = np.isfinite(frame[list(BASE_FEATURES)].to_numpy(dtype=float, na_value=np.nan)).all(axis=1)
    missing_allowed = np.ones(len(frame), dtype=bool)
    for col in ("ratio_diff_60m", "ratio_acceleration"):
        missing_allowed &= ~frame[col].isna().to_numpy() | ~observed[:, 2]
    for col in THREE_HOUR_FEATURES:
        missing_allowed &= ~frame[col].isna().to_numpy() | missing_history
    return (
        frame.partial_history_usable.eq(True).fillna(False).to_numpy(dtype=bool)
        & frame.feature_valid.eq(False).fillna(False).to_numpy(dtype=bool)
        & ~frame.classification_eligible.eq(True).fillna(False).to_numpy(dtype=bool)
        & observed[:, :2].all(axis=1) & missing_history & matched & required
        & ~np.isinf(features).any(axis=1) & missing_allowed & label_valid
    )

