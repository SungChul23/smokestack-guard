"""#101 국내 실측과 S3-C 대만 SOx 데이터 준비 로직을 재사용한다."""
from config import MODELS
from legacy import load


def prepare(model_id, input_path, normalized_silver_confirmed, batch_size):
    if MODELS[model_id]["source"] == "ktms":
        domestic = load("dataset", domestic=True)
        datasets, metadata = domestic.prepare("N4.1-C", batch_size)
        contract = load("config", domestic=True)
        metadata.update(timezone=contract.TIMEZONE, periods_end_exclusive=contract.PERIODS,
                        embargo_minutes=contract.EMBARGO_MINUTES,
                        collection_gap={"start": contract.GAP_START, "end": contract.GAP_END,
                                        "timezone": contract.TIMEZONE},
                        independent_evaluation_reserved_from=contract.GAP_END,
                        evaluation_role="pre-gap temporal holdout; prior repeated use may make this exploratory")
        return datasets, metadata, {}
    if not input_path or not normalized_silver_confirmed:
        raise ValueError("S3-C 대만 입력 채널과 정규화 Silver 확인 필요")
    taiwan = load("v2.dataset")
    prepared = taiwan.prepare(input_path, "S3-C", batch_size=batch_size,
                              normalized_silver_confirmed=normalized_silver_confirmed)
    prepared["metadata"].update(timezone="Asia/Taipei", evaluation_role="Taiwan historical holdout")
    return prepared["datasets"], prepared["metadata"], prepared["catalogs"]

