"""#103 V5.1 CatBoost 모델 등록 및 설정."""
from .common import config as BASE
FEATURE_COLUMNS = BASE.FEATURE_COLUMNS
CEMS_INPUT_URI = BASE.CEMS_INPUT_URI
REGION = BASE.REGION
ATHENA_DATABASE = BASE.ATHENA_DATABASE
ATHENA_WORKGROUP = BASE.ATHENA_WORKGROUP
ATHENA_TABLE = "ktms_ml_ready"
SNAPSHOT_ID = 9090549909684970019
CATBOOST_VERSION = "1.2.10"
MODEL_VERSION = "V5.1"
MODEL_BUCKET = "sagemaker-ap-northeast-2-952900391026"
OUTPUT_PREFIX = "e-ml-training-5/CatBoost"
DEFAULT_OUTPUT_URI = f"s3://{MODEL_BUCKET}/{OUTPUT_PREFIX}"
STOPPING_ROUNDS = 30
EARLY_STOPPING_METRIC = "PRAUC:type=Classic;use_weights=False"
MODELS = {
    "N5.1-C": {"pollutant": "nox", "source": "ktms",
               "baseline": "N5.0-C", "scale_pos_weight": 10},
    "S5.1-C": {"pollutant": "sox", "source": "tw_cems",
               "baseline": "S5.0-C", "scale_pos_weight": 5},
}
MODELS["N5.2-C"] = {**MODELS["N5.1-C"], "baseline": "N5.1-C",
                    "model_version": "V5.2", "select_by_validation_ap": True}


def job_name_prefix(model_id):
    version = MODELS[model_id].get("model_version", MODEL_VERSION)
    return f"e-ml-{version.lower().replace('.', '-')}-{model_id.lower().replace('.', '-')}-"

