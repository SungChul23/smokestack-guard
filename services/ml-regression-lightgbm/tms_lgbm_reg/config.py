"""#111 LightGBM 회귀 모델과 입력 계약."""
from .common.config import CEMS_INPUT_URI, FEATURE_COLUMNS, REGION

LIGHTGBM_VERSION = "4.6.0"
MODEL_BUCKET = "sagemaker-ap-northeast-2-952900391026"
OUTPUT_URI = f"s3://{MODEL_BUCKET}/e-ml-training-6"
MODELS = {
    "N6.1-R": ("nox", "ktms", "direct"),
    "N6.2-R": ("nox", "ktms", "delta"),
    "S6.1-R": ("sox", "tw_cems", "direct"),
    "S6.2-R": ("sox", "tw_cems", "delta"),
}
MODEL_SETTINGS = {
    "objective": "regression", "boosting_type": "gbdt", "n_estimators": 300,
    "learning_rate": .05, "num_leaves": 31, "max_depth": 6,
    "min_child_samples": 50, "random_state": 42, "n_jobs": 4, "metric": "None",
}
STOPPING_ROUNDS = 30
SURGE_DELTA_PP = 20.0

