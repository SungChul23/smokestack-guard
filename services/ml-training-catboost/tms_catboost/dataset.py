"""#101 국내 실측과 S3-C 대만 SOx 데이터 준비 로직을 재사용한다."""
from tempfile import TemporaryDirectory

import numpy as np

from .config import MODELS, SNAPSHOT_ID
from .domestic import config as domestic_config, dataset as domestic
from .taiwan import dataset as taiwan


def prepare(model_id, input_path, normalized_silver_confirmed, batch_size):
    if MODELS[model_id]["source"] == "ktms":
        if domestic_config.SNAPSHOT_ID != SNAPSHOT_ID:
            raise ValueError("V5.1과 #101의 국내 학습 Snapshot이 다릅니다")
        with TemporaryDirectory(prefix="v51-ktms-") as directory:
            files, provenance = domestic._read_snapshot("N4.1-C", batch_size, directory)
            datasets, audit = domestic._prepare_batches(files, "N4.1-C", batch_size)
            catalogs = _domestic_event_history(domestic, files, datasets, batch_size)
        metadata = {"athena_input": provenance, "audit": audit}
        metadata.update(timezone=domestic_config.TIMEZONE, periods_end_exclusive=domestic_config.PERIODS,
                        embargo_minutes=domestic_config.EMBARGO_MINUTES,
                        collection_gap={"start": domestic_config.GAP_START, "end": domestic_config.GAP_END,
                                        "timezone": domestic_config.TIMEZONE},
                        independent_evaluation_reserved_from=domestic_config.GAP_END,
                        evaluation_role="pre-gap temporal holdout; prior repeated use may make this exploratory")
        return datasets, metadata, catalogs
    if not input_path or not normalized_silver_confirmed:
        raise ValueError("S3-C 대만 입력 채널과 정규화 Silver 확인 필요")
    prepared = taiwan.prepare(input_path, "S3-C", batch_size=batch_size,
                              normalized_silver_confirmed=normalized_silver_confirmed)
    prepared["metadata"].update(timezone="Asia/Taipei", evaluation_role="Taiwan historical holdout")
    return prepared["datasets"], prepared["metadata"], prepared["catalogs"]


def _domestic_event_history(domestic, files, datasets, batch_size):
    """#101의 사건 키에 T-60 시점의 정확한 이력만 추가한다."""
    columns = ("stack_code", "item_code", "measured_at", "ratio_pct",
               "measure_value", "standard_value", "data_source")
    index = domestic.ObservationIndex(domestic.batches(files, columns, batch_size))
    catalogs = {}
    for name in ("validation", "test"):
        data = datasets[name]
        if not np.array_equal(data["keys"], index.keys_for(data["rows"])):
            raise ValueError("국내 평가 관측 키 계약 불일치")
        entries = data["event_keys"]
        history = np.column_stack([index.lookup(entries - offset)[0] for offset in range(2, 8)])
        complete = np.isfinite(history).all(axis=1)
        groups = np.where(complete, np.where((history >= 90).any(axis=1), "B", "A"), "C")
        catalogs[name] = {"ratio60": history[:, 0], "group": groups}
    return catalogs

