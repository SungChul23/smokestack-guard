"""대만 ML-ready Feature 순서와 회귀 적격성."""
import pandas as pd

FEATURE_COLUMNS = (
    "ratio_pct", "headroom_pct",
    "ratio_lag_30m", "ratio_lag_60m", "ratio_lag_90m",
    "ratio_lag_120m", "ratio_lag_150m",
    "ratio_diff_30m", "ratio_diff_60m", "ratio_acceleration",
    "ratio_rolling_mean_1h", "ratio_rolling_mean_3h",
    "ratio_rolling_std_3h", "ratio_rolling_max_3h", "ratio_range_3h",
    "ratio_slope_3h", "rise_count_3h",
    "hour_sin", "hour_cos", "month_sin", "month_cos", "day_of_week",
)


def _eligibility_mask(data: pd.DataFrame, task: str) -> pd.Series:
    """검증된 내부 입력에서 기존 플래그의 참 여부만 선택한다."""
    return (
        data["feature_valid"].eq(True) & data[f"{task}_eligible"].eq(True)
    ).fillna(False)
