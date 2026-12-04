"""V4 국내 실측 전용 설정."""
from ..common import config as legacy_config
ATHENA_DATABASE = legacy_config.ATHENA_DATABASE
ATHENA_WORKGROUP = legacy_config.ATHENA_WORKGROUP
REGION = legacy_config.REGION
ATHENA_TABLE = "ktms_ml_ready"
SNAPSHOT_ID = 9090549909684970019
FEATURE_COLUMNS = legacy_config.FEATURE_COLUMNS
LOAD_COLUMNS = legacy_config.LOAD_COLUMNS
MODELS = {
    "N4.1-C": {"pollutant": "nox", "task": "classification", "scale_pos_weight": 10, "partial": False},
    "S4.1-C": {"pollutant": "sox", "task": "classification", "scale_pos_weight": 5, "partial": True},
    "N4.1-R": {"pollutant": "nox", "task": "regression", "partial": False},
    "S4.1-R": {"pollutant": "sox", "task": "regression", "partial": False},
}
for model_id, weight in (("N4.2-C-W5", 5), ("N4.2-C-W20", 20), ("N4.2-C-W30", 30), ("N4.2-C-W100", 100)):
    MODELS[model_id] = {**MODELS["N4.1-C"], "scale_pos_weight": weight}

PERIODS = {"train": ("2026-10-31", "2026-11-21"),
           "validation": ("2026-11-21", "2026-11-25"),
           "test": ("2026-11-25", "2026-11-27 17:00")}
TIMEZONE = "Asia/Seoul"
EMBARGO_MINUTES = 60
GAP_START = "2026-11-27 17:00"
GAP_END = "2026-11-30 13:00"
