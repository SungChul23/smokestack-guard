"""LightGBM 완료 아티팩트에서 확인한 비교 코호트."""
import pandas as pd

from .config import CEMS_INPUT_URI

BASELINES = {
    "nox": {
        "models": ["N6.1-R", "N6.2-R"],
        "rows": {"train": 1428298, "validation": 291013, "test": 198764},
        "evaluation_cohort_sha256": {
            "validation": "54eacd761debe10e379cfe84e1cefd29604256c7bc44615d811b175f3876ca07",
            "test": "1d8185f23aa03a10eee8afc5888fcf19e114566f6bb4a5884987f3b1f82ba817",
        },
        "current_ratio_sha256": {
            "validation": "5b94d4fa0ffe4f3d6fc1a65a568416ec36020f0e7e3589001b0778cad57fc5be",
            "test": "98bae6c8d7ca9de9b32a43b003a57f243946788046ab3116ff6a1051f7c5941b",
        },
        "athena_input": {
            "database": "tms_silver2", "table": "ktms_ml_ready", "snapshot_id": "9090549909684970019",
            "query_start": "2026-10-30T21:30:00+09:00", "query_end_exclusive": "2026-11-27T17:00:00+09:00",
        },
        "periods": {"train": ["2026-10-31", "2026-11-21"],
                    "validation": ["2026-11-21", "2026-11-25"],
                    "test": ["2026-11-25", "2026-11-27 17:00"]},
    },
    "sox": {
        "models": ["S6.1-R", "S6.2-R"],
        "rows": {"train": 4308104, "validation": 990968, "test": 1190548},
        "evaluation_cohort_sha256": {
            "validation": "3c6c7bcca94e82a0dcc63cb38acf999f89eb285cf75658b1c522995206d76656",
            "test": "c10c435149c1c53bfad8299446a47204beb09194a495b45ab3d5a79b74d2b186",
        },
        "current_ratio_sha256": {
            "validation": "a7257cb6a5d10e4ae3c1a3a53e423e923d3b28612983e5975b873d9173ac53f4",
            "test": "421f55231d5a62d86bb818de4f29369262e8f72f0792c7a3c97e3b92b982aa8e",
        },
        "periods": {"train_start": "2023-11-01T00:00:00+08:00",
                    "train_end_exclusive": "2025-10-31T23:00:00+08:00",
                    "validation_start": "2025-11-01T00:00:00+08:00",
                    "validation_end_exclusive": "2026-04-30T23:00:00+08:00",
                    "test_start": "2026-05-01T00:00:00+08:00",
                    "test_end_exclusive": "2026-11-01T00:00:00+08:00"},
    },
}


def check_source_and_periods(metadata, source, baseline):
    if source == "ktms":
        actual = metadata["athena_input"]
        if any(actual.get(key) != value for key, value in baseline["athena_input"].items()):
            raise ValueError("LightGBM 국내 입력 스냅샷 또는 조회 기간과 불일치")
        periods = {key: list(value) for key, value in metadata["periods_end_exclusive"].items()}
        if (periods != baseline["periods"] or metadata["timezone"] != "Asia/Seoul"
                or metadata["embargo_minutes"] != 60):
            raise ValueError("LightGBM 국내 분할·시간대·embargo와 불일치")
    elif (metadata["source_s3_uri"] != CEMS_INPUT_URI or metadata["timezone"] != "Asia/Taipei"
          or metadata["label_horizon_minutes"] != 60
          or any(pd.Timestamp(metadata[key]) != pd.Timestamp(value) for key, value in baseline["periods"].items())):
        raise ValueError("LightGBM 대만 입력 경로 또는 시간 분할과 불일치")

