"""#103 V5.0 LightGBM 모델 등록 및 설정."""
from legacy import load

BASE = load("config")
FEATURE_COLUMNS = BASE.FEATURE_COLUMNS
CEMS_INPUT_URI = BASE.CEMS_INPUT_URI
REGION = BASE.REGION
ATHENA_DATABASE = BASE.ATHENA_DATABASE
ATHENA_WORKGROUP = BASE.ATHENA_WORKGROUP
ATHENA_TABLE = "ktms_ml_ready"
SNAPSHOT_ID = 9090549909684970019
LIGHTGBM_VERSION = "4.6.0"
MODEL_VERSION = "V5.0"
STOPPING_ROUNDS = 30
MODELS = {
    "N5.0-C": {"pollutant": "nox", "source": "ktms",
               "baseline": "N4.1-C W10", "scale_pos_weight": 10},
    "S5.0-C": {"pollutant": "sox", "source": "tw_cems",
               "baseline": "S3-C W5", "scale_pos_weight": 5},
}

