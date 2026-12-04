"""고정 국내 실측 Athena Snapshot 조회와 배치 데이터 준비."""
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from .config import FEATURE_COLUMNS, LOAD_COLUMNS, MODELS, PERIODS, TIMEZONE, EMBARGO_MINUTES, GAP_START
from .config import ATHENA_DATABASE, ATHENA_TABLE, ATHENA_WORKGROUP, REGION, SNAPSHOT_ID
from .contract import eligibility, validate_contract
from ..common import dataset as legacy_dataset

UNIT = 30 * 60 * 10**9
STRIDE = 2**24


def times(raw):
    value = pd.to_datetime(raw, errors="raise")
    if value.dt.tz is None:
        value = value.dt.tz_localize(TIMEZONE)
    elif str(value.dt.tz) != TIMEZONE:
        raise ValueError("국내 measured_at은 naive KST 또는 Asia/Seoul만 허용; UTC 임의 보정 금지")
    if value.isna().any() or (value.dt.minute % 30).any() or value.dt.second.any() or value.dt.microsecond.any() or value.dt.nanosecond.any():
        raise ValueError("정확한 30분 관측 슬롯 필요")
    return value


def _read_snapshot(model_id, batch_size, directory):
    """고정 Snapshot을 한 번 조회하고 필요한 컬럼만 작업 디스크에 적재한다."""
    import boto3

    pollutant = MODELS[model_id]["pollutant"]
    start = pd.Timestamp(PERIODS["train"][0]) - pd.Timedelta(minutes=150)
    end = pd.Timestamp(GAP_START)
    # 승인 플래그가 없는 스냅샷도 완전 이력으로 학습할 수 있도록 선택 컬럼은 결과에서 확인한다.
    sql = (
        f'SELECT * FROM "{ATHENA_DATABASE}"."{ATHENA_TABLE}" FOR VERSION AS OF {SNAPSHOT_ID} '
        f"WHERE item_code = '{pollutant}' "
        f"AND measured_at >= TIMESTAMP '{start:%Y-%m-%d %H:%M:%S}' "
        f"AND measured_at < TIMESTAMP '{end:%Y-%m-%d %H:%M:%S}'"
    )
    session = boto3.Session(region_name=REGION)
    files = []
    query_id = None
    for batch in legacy_dataset._read_athena_batches(
        sql, batch_size=batch_size, boto3_session=session
    ):
        query_id = getattr(batch, "query_metadata", {}).get("QueryExecutionId") or query_id
        if batch.empty:
            continue
        batch["measured_at"] = times(batch["measured_at"])
        if (not batch["item_code"].eq(pollutant).fillna(False).all()
            or not batch["measured_at"].ge(start.tz_localize(TIMEZONE)).all()
            or not batch["measured_at"].lt(end.tz_localize(TIMEZONE)).all()):
            raise ValueError("Athena 결과의 물질 또는 관측 기간이 조회 조건과 다릅니다")
        if "data_source" not in batch:
            batch["data_source"] = "ktms"
        validate_contract(batch, "ktms")
        columns = list(LOAD_COLUMNS)
        if "partial_history_usable" in batch:
            columns.append("partial_history_usable")
        path = Path(directory) / f"{len(files):06d}.parquet"
        projected = batch.loc[:, columns]
        projected.attrs.clear()
        projected.to_parquet(path, index=False)
        files.append(path)
    if not files:
        raise ValueError("Athena 스냅샷에서 조회한 학습 데이터가 없습니다")
    return files, {
        "database": ATHENA_DATABASE, "table": ATHENA_TABLE, "snapshot_id": str(SNAPSHOT_ID),
        "workgroup": ATHENA_WORKGROUP, "region": REGION, "query_execution_id": query_id,
        "pollutant": pollutant, "query_start": start.tz_localize(TIMEZONE).isoformat(),
        "query_end_exclusive": end.tz_localize(TIMEZONE).isoformat(),
    }


def batches(files, columns, batch_size):
    for path in files:
        parquet = pq.ParquetFile(path)
        available = [column for column in columns if column in parquet.schema_arrow.names]
        for batch in parquet.iter_batches(columns=available, batch_size=batch_size, use_threads=False):
            yield batch.to_pandas()


class ObservationIndex:
    def __init__(self, batches):
        self.groups = {}
        chunks = []
        for frame in batches:
            if not frame.data_source.eq("ktms").all():
                raise ValueError("국내 실측 외 출처 포함")
            keys = self.keys_for(frame, register=True)
            chunks.append((keys, *(frame[c].to_numpy(dtype=float, na_value=np.nan)
                                  for c in ("ratio_pct", "measure_value", "standard_value"))))
        if not chunks:
            raise ValueError("빈 데이터")
        keys = np.concatenate([c[0] for c in chunks])
        order = np.argsort(keys, kind="stable")
        self.keys = keys[order]
        self.values = [np.concatenate([c[j] for c in chunks])[order] for j in (1, 2, 3)]
        if (np.diff(self.keys) == 0).any():
            raise ValueError("중복 굴뚝/물질/시각")

    def keys_for(self, data, register=False):
        slot = times(data.measured_at).dt.tz_localize(None).to_numpy(dtype="datetime64[ns]").astype("int64") // UNIT
        if ((slot < 0) | (slot >= STRIDE)).any():
            raise ValueError("관측 시간 범위 오류")
        codes, unique = pd.factorize(pd.MultiIndex.from_frame(data[["stack_code", "item_code"]]), sort=False)
        mapping = []
        for pair in unique:
            if pair not in self.groups:
                if not register:
                    raise ValueError("두 스캔 관측 키 불일치")
                self.groups[pair] = len(self.groups)
            mapping.append(self.groups[pair])
        return np.asarray(mapping, dtype=np.int64)[codes] * STRIDE + slot

    def lookup(self, keys):
        pos = np.searchsorted(self.keys, keys)
        safe = np.minimum(pos, len(self.keys)-1)
        found = (pos < len(self.keys)) & (self.keys[safe] == keys)
        return (*[np.where(found, v[safe], np.nan) for v in self.values], found)


def prepare(model_id, batch_size=65536):
    if model_id not in MODELS:
        raise ValueError("미지원 V4 국내 실측 모델")
    legacy_dataset._batch_size(batch_size)
    with TemporaryDirectory(prefix="v4-ktms-") as directory:
        files, provenance = _read_snapshot(model_id, batch_size, directory)
        datasets, audit = _prepare_batches(files, model_id, batch_size)
    return datasets, {"athena_input": provenance, "audit": audit}


def _prepare_batches(files, model_id, batch_size):
    compact = ("stack_code", "item_code", "measured_at", "ratio_pct",
               "measure_value", "standard_value", "data_source")
    model = MODELS[model_id]
    index = ObservationIndex(batches(files, compact, batch_size))
    chunks = {name: [] for name in PERIODS}
    audit = {name: {"population_rows": 0, "complete": 0, "partial": 0, "positive": 0} for name in PERIODS}
    for frame in batches(files, (*LOAD_COLUMNS, "partial_history_usable"), batch_size):
        keys = index.keys_for(frame)
        history = np.column_stack([index.lookup(keys-j)[0] for j in range(6)])
        complete = np.isfinite(history).all(axis=1)
        # 저장 lag가 실제 과거 관측과 맞는지 검증. 불연속 이력을 다른 행으로 연결하지 않는다.
        columns = ["ratio_pct", *[f"ratio_lag_{30*j}m" for j in range(1, 6)]]
        saved = frame[columns].to_numpy(dtype=float, na_value=np.nan)
        scope = np.zeros(len(frame), dtype=bool)
        for start, end in PERIODS.values():
            scope |= (frame.measured_at.ge(pd.Timestamp(start, tz=TIMEZONE))
                      & frame.measured_at.lt(pd.Timestamp(end, tz=TIMEZONE) - pd.Timedelta(minutes=EMBARGO_MINUTES))
                      & frame.item_code.eq(model["pollutant"])).to_numpy()
        flagged = frame.feature_valid.eq(True).fillna(False).to_numpy(dtype=bool) & scope
        if (flagged & (~complete | ~(saved == history).all(axis=1))).any():
            raise ValueError("완전 이력 플래그와 실제 6슬롯 불일치; export 과거 문맥/생성 계약 확인 필요")
        if model["task"] == "classification":
            accepted = frame.classification_eligible.eq(True).fillna(False).to_numpy(dtype=bool) & complete
            partial = np.zeros(len(frame), dtype=bool)
            if model["partial"]:
                masks = eligibility(frame, index, normalized_silver_confirmed=True)
                partial = masks.partial.to_numpy(dtype=bool)
                matched = ((saved == history) | (np.isnan(saved) & np.isnan(history))).all(axis=1)
                if (scope & masks.partial.to_numpy() & ~matched).any():
                    raise ValueError("부분 이력 lag와 실제 과거 관측 불일치")
                # 누락 슬롯을 채운 유한 lag를 부분 행으로 받아들이지 않는다.
                missing_lag = ~np.isfinite(history)
                consistent = ((saved == history) | (np.isnan(saved) & missing_lag)).all(axis=1)
                accepted |= masks.partial.to_numpy() & consistent
        else:
            partial = np.zeros(len(frame), dtype=bool)
            accepted = frame.regression_eligible.eq(True).fillna(False).to_numpy(dtype=bool) & complete
            future = index.lookup(keys+2)
            y = frame.label_ratio_60m.to_numpy(dtype=float, na_value=np.nan)
            if (accepted & scope & (~future[3] | ~np.isfinite(future[0]) | (y != future[0]))).any():
                raise ValueError("회귀 Label과 정확히 60분 후 실측 불일치")
        for name, (start, end) in PERIODS.items():
            # Test에도 수집 중단 이전 미래 60분이 있어야 하므로 동일 embargo 적용.
            stop = pd.Timestamp(end, tz=TIMEZONE) - pd.Timedelta(minutes=EMBARGO_MINUTES)
            period = frame.measured_at.ge(pd.Timestamp(start, tz=TIMEZONE)) & frame.measured_at.lt(stop) & frame.item_code.eq(model["pollutant"])
            chosen = period.to_numpy() & accepted
            audit[name]["population_rows"] += int(period.sum())
            if not chosen.any():
                continue
            label = "label_entry_60m" if model["task"] == "classification" else "label_ratio_60m"
            packed = frame.loc[chosen, [*FEATURE_COLUMNS, label, "stack_code", "item_code", "measured_at"]].copy()
            packed["history_cohort"] = np.where(partial[chosen], "partial", "complete")
            packed["observation_key"] = keys[chosen]
            chunks[name].append(packed)
            audit[name]["complete"] += int(packed.history_cohort.eq("complete").sum())
            audit[name]["partial"] += int(packed.history_cohort.eq("partial").sum())
            if model["task"] == "classification":
                audit[name]["positive"] += int(packed[label].eq(1).sum())
    events_by_split = {}
    if model["task"] == "classification":
        keys = index.keys
        current, measure, standard = index.values
        previous = index.lookup(keys - 1)
        entries = keys[(current >= 90) & np.isfinite(current) & np.isfinite(measure)
                       & np.isfinite(standard) & (standard > 0) & previous[3]
                       & np.isfinite(previous[1]) & np.isfinite(previous[0])
                       & (previous[0] < 90) & (previous[2] == standard)]
        event_time = pd.to_datetime((entries % STRIDE) * UNIT)
        for name, (start, end) in PERIODS.items():
            events_by_split[name] = entries[(event_time >= pd.Timestamp(start)) & (event_time < pd.Timestamp(end))]
            audit[name]["observed_entry_events"] = len(events_by_split[name])
    del index
    datasets = {}
    for name, parts in chunks.items():
        if not parts:
            raise ValueError(f"{name}: 적격 데이터 없음")
        packed = pd.concat(parts, ignore_index=True).sort_values("measured_at", kind="stable", ignore_index=True)
        parts.clear()
        label = "label_entry_60m" if model["task"] == "classification" else "label_ratio_60m"
        if name in events_by_split:
            events = events_by_split[name]
            positive_keys = packed.loc[packed[label].eq(1), "observation_key"].to_numpy()
            audit[name]["eligible_entry_events"] = int(
                (np.isin(events - 2, positive_keys) | np.isin(events - 1, positive_keys)).sum()
            )
        datasets[name] = {"X": packed[list(FEATURE_COLUMNS)], "y": packed[label],
                          "rows": packed[["stack_code", "item_code", "measured_at", "history_cohort"]],
                          "keys": packed["observation_key"].to_numpy(),
                          "event_keys": events_by_split.get(name)}
    return datasets, audit
