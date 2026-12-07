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

MODELS = {"C6-C": "partial", "C6-R": "direct"}
CATBOOST_VERSION = "1.2.10"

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
    if source not in ("ktms", "tw_cems"):
        raise ValueError("국내·대만 실측만 허용합니다")


TAIWAN_TIMEZONE = "Asia/Taipei"
TAIWAN_PERIOD = ("2023-11-01", "2026-11-01")
TAIWAN_SILVER = "tw_cems"
ML_READY_ROOT = f"{OUTPUT_URI}/tw-cems-co"
ML_READY_MANIFEST = "build.json"

MODEL_SETTINGS = dict(loss_function="RMSE", eval_metric="RMSE", task_type="CPU", iterations=300,
                      depth=6, learning_rate=.05, l2_leaf_reg=3, random_seed=42,
                      thread_count=4, use_best_model=False, allow_writing_files=False)
