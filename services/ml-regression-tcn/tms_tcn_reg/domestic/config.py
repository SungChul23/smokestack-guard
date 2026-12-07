"""V4 국내 실측 전용 설정."""
from ..common import config as legacy_config
ATHENA_DATABASE = legacy_config.ATHENA_DATABASE
ATHENA_WORKGROUP = legacy_config.ATHENA_WORKGROUP
REGION = legacy_config.REGION
ATHENA_TABLE = "ktms_ml_ready"
SNAPSHOT_ID = 9090549909684970019
FEATURE_COLUMNS = legacy_config.FEATURE_COLUMNS
LOAD_COLUMNS = legacy_config.LOAD_COLUMNS
MODELS = {model_id: {"pollutant": "nox"} for model_id in ("N6.5-R", "N6.6-R")}

PERIODS = {"train": ("2026-10-31", "2026-11-21"),
           "validation": ("2026-11-21", "2026-11-25"),
           "test": ("2026-11-25", "2026-11-27 17:00")}
TIMEZONE = "Asia/Seoul"
EMBARGO_MINUTES = 60
GAP_START = "2026-11-27 17:00"
GAP_END = "2026-11-30 13:00"
