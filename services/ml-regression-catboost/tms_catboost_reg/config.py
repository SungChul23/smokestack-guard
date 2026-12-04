"""#111 CatBoost 회귀 모델과 입력 계약."""
from .common.config import CEMS_INPUT_URI, FEATURE_COLUMNS, REGION

CATBOOST_VERSION = "1.2.10"
MODEL_BUCKET = "sagemaker-ap-northeast-2-952900391026"
OUTPUT_URI = f"s3://{MODEL_BUCKET}/e-ml-training-6"
MODELS = {
    "N6.3-R": ("nox", "ktms", "direct"),
    "N6.4-R": ("nox", "ktms", "delta"),
    "S6.3-R": ("sox", "tw_cems", "direct"),
    "S6.4-R": ("sox", "tw_cems", "delta"),
}
MODEL_SETTINGS = {
    "loss_function": "RMSE", "eval_metric": "RMSE", "task_type": "CPU",
    "iterations": 300, "depth": 6, "learning_rate": .05, "l2_leaf_reg": 3,
    "random_seed": 42, "thread_count": 4, "use_best_model": False,
}
SURGE_DELTA_PP = 20.0
