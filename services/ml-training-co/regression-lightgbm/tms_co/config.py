"""Issue #115 국내 실측 CO 계약."""
REGION = "ap-northeast-2"
ATHENA_DATABASE = "tms_silver2"
ATHENA_TABLE = "ktms_ml_ready"
ATHENA_WORKGROUP = "tms-eda"
SNAPSHOT_ID = 1581591600093475885
TIMEZONE = "Asia/Seoul"
EMBARGO_MINUTES = 60
PERIODS = {
    "train": ("2026-11-11", "2026-11-26"),
    "validation": ("2026-11-26", "2026-12-02"),
    "test": ("2026-12-02", "2026-12-06"),
}
MODEL_BUCKET = "sagemaker-ap-northeast-2-952900391026"
OUTPUT_URI = f"s3://{MODEL_BUCKET}/e-ml-training-7/CO"
SURGE_DELTA_PP = 20.0

MODELS = {"C2-R": "delta"}
MODEL_SETTINGS = dict(objective="regression", boosting_type="gbdt", n_estimators=300,
                      learning_rate=.05, num_leaves=31, max_depth=6, min_child_samples=50,
                      random_state=42, n_jobs=4, metric="None")
LIGHTGBM_VERSION = "4.6.0"
STOPPING_ROUNDS = 30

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
NUMERIC_COLUMNS = (*FEATURE_COLUMNS, "measure_value", "standard_value",
                   "label_entry_60m", "label_ratio_60m")
FLAG_COLUMNS = ("feature_valid", "classification_eligible", "regression_eligible", "partial_history_usable")
VERSION_VALUES = {"feature_version": "v1", "label_version": "v1",
                  "quality_policy_version": "v2"}
STRING_COLUMNS = ("stack_code", "item_code", *VERSION_VALUES)
REQUIRED_COLUMNS = ("stack_code", "item_code", "measured_at",
                    *NUMERIC_COLUMNS, *FLAG_COLUMNS, *VERSION_VALUES)
LOAD_COLUMNS = (*REQUIRED_COLUMNS, "data_source")



def check_source(source):
    if source != "ktms":
        raise ValueError("국내 실측 K-TMS만 허용합니다")
