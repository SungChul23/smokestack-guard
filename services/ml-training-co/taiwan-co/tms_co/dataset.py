"""국내 실측 CO 고정 스냅샷과 30분 슬롯 검증."""
import hashlib
import json

import numpy as np
import pandas as pd

from .config import (ATHENA_DATABASE, ATHENA_TABLE, ATHENA_WORKGROUP,
                     EMBARGO_MINUTES, FEATURE_COLUMNS, LOAD_COLUMNS, MODELS,
                     PERIODS, REGION, SNAPSHOT_ID, TIMEZONE)
from .contract import validate_contract


UNIT = 30 * 60 * 10**9
STRIDE = 2**24


def times(raw, timezone=TIMEZONE):
    value = pd.to_datetime(raw, errors="raise")
    if value.dt.tz is None:
        value = value.dt.tz_localize(timezone)
    elif str(value.dt.tz) != timezone:
        raise ValueError("measured_at 시간대가 출처 계약과 다릅니다")
    if value.isna().any() or (value.dt.minute % 30).any() or value.dt.second.any() or value.dt.microsecond.any() or value.dt.nanosecond.any():
        raise ValueError("정확한 30분 관측 슬롯 필요")
    return value


class ObservationIndex:
    def __init__(self, batches, source="ktms", timezone=TIMEZONE):
        self.timezone = timezone
        self.groups = {}
        chunks = []
        for frame in batches:
            if not frame.data_source.eq(source).all():
                raise ValueError("요청한 실측 출처와 행 출처 불일치")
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
        slot = times(data.measured_at, self.timezone).dt.tz_localize(None).to_numpy(dtype="datetime64[ns]").astype("int64") // UNIT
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



KEY = ["stack_code", "item_code", "measured_at"]
ENTRY = "label_entry_60m"
REGRESSION = "label_ratio_60m"
LAG_COLS = ("ratio_pct", *(f"ratio_lag_{30*j}m" for j in range(1, 6)))


def _bounds():
    start = pd.Timestamp(PERIODS["validation"][0]) - pd.Timedelta(minutes=150)
    return start, pd.Timestamp(PERIODS["test"][1])


def _read_snapshot():
    import boto3
    import awswrangler as wr

    start, end = _bounds()
    columns = ", ".join(f'"{col}"' for col in LOAD_COLUMNS)
    sql = (
        f'SELECT {columns} FROM "{ATHENA_DATABASE}"."{ATHENA_TABLE}" FOR VERSION AS OF {SNAPSHOT_ID} '
        f"WHERE item_code = 'co' AND data_source = 'ktms' "
        f"AND measured_at >= TIMESTAMP '{start:%Y-%m-%d %H:%M:%S}' "
        f"AND measured_at < TIMESTAMP '{end:%Y-%m-%d %H:%M:%S}'"
    )
    frame = wr.athena.read_sql_query(
        sql=sql, database=ATHENA_DATABASE, workgroup=ATHENA_WORKGROUP,
        ctas_approach=False, keep_files=True, boto3_session=boto3.Session(region_name=REGION),
        result_reuse_configuration={"ResultReuseByAgeConfiguration": {
            "Enabled": True, "MaxAgeInMinutes": 60,
        }},
    )
    stats = frame.query_metadata
    return frame, {
        "database": ATHENA_DATABASE, "table": ATHENA_TABLE, "snapshot_id": str(SNAPSHOT_ID),
        "workgroup": ATHENA_WORKGROUP, "region": REGION,
        "query_execution_id": stats.get("QueryExecutionId"),
        "statistics": {key: stats.get("Statistics", {}).get(key)
                       for key in ("DataScannedInBytes", "ResultReuseInformation")},
        "query_start": start.tz_localize(TIMEZONE).isoformat(),
        "query_end_exclusive": end.tz_localize(TIMEZONE).isoformat(),
    }


def _array(frame, column):
    return frame[column].to_numpy(dtype=float, na_value=np.nan)


def _flag(frame, column, value=True):
    return frame[column].eq(value).fillna(False).to_numpy(dtype=bool)


def _valid(observation):
    ratio, value, standard, found = observation
    return found & np.isfinite(ratio) & np.isfinite(value) & np.isfinite(standard) & (standard > 0)


def _stable_standard(window):
    standard = window[0][2]
    stable = _valid(window[0])
    for _, _, other, found in window.values():
        stable &= ~found | (np.isfinite(other) & (other == standard))
    return stable


def _event_catalog(index, start, end):
    keys = index.keys
    previous = index.lookup(keys - 1)
    current = (*index.values, np.ones(len(keys), dtype=bool))
    events = keys[_valid(current) & _valid(previous) & (current[0] >= 90)
                  & (previous[0] < 90) & (previous[2] == current[2])]
    clock = pd.to_datetime((events % STRIDE) * UNIT)
    events = events[(clock >= pd.Timestamp(start)) & (clock < pd.Timestamp(end))]
    history = np.column_stack([index.lookup(events - j)[0] for j in range(2, 8)])
    first = np.r_[True, np.diff(events // STRIDE) != 0] if len(events) else np.zeros(0, dtype=bool)
    return {
        "events": events, "first_observed_by_stack": first,
        "recent_no_exceedance": np.isfinite(history).all(axis=1) & (history < 90).all(axis=1),
    }


def signature(rows, y):
    records = rows[KEY].assign(label=np.asarray(y)).sort_values(KEY)
    digest = hashlib.sha256()
    for stack, item, clock, label in records.itertuples(index=False, name=None):
        line = json.dumps((stack, item, clock.isoformat(), float(label)), ensure_ascii=False, allow_nan=False)
        digest.update((line + "\n").encode("utf-8"))
    return digest.hexdigest()


def prepare_frame(frame, model_id, *, periods=None, source="ktms", timezone=TIMEZONE):
    """확정 ML-ready 값은 유지하고 실제 슬롯으로 적격성을 다시 검증한다."""
    kind = MODELS[model_id]
    is_taiwan = source == "tw_cems"
    bounds = periods if periods is not None else {k: v for k, v in PERIODS.items() if k != "train"}
    start, end = (pd.Timestamp(bounds["train"][0]), pd.Timestamp(bounds["train"][1])) if is_taiwan else _bounds()
    frame = frame.copy(deep=False)
    frame["measured_at"] = times(frame["measured_at"], timezone)
    if frame.empty or not frame.measured_at.between(start.tz_localize(timezone),
                                                     end.tz_localize(timezone), inclusive="left").all():
        raise ValueError("CO 입력이 비었거나 고정 조회 범위를 벗어났습니다")
    validate_contract(frame, source)
    index = ObservationIndex([frame], source, timezone)
    keys = index.keys_for(frame)
    window = {j: index.lookup(keys + j) for j in range(-5, 3)}
    history = np.column_stack([window[-j][0] for j in range(6)])
    observed = np.column_stack([_valid(window[-j]) for j in range(6)])
    complete = observed.all(axis=1)
    # 정확한 슬롯이 없는 경우 저장 lag 역시 NaN이어야 한다.
    saved = frame[list(LAG_COLS)].to_numpy(dtype=float, na_value=np.nan)
    matched = np.isclose(saved, history, rtol=0, atol=1e-9, equal_nan=True).all(axis=1)
    in_scope = np.zeros(len(frame), dtype=bool)
    masks = {}
    for split, (lo, hi) in bounds.items():
        cut = pd.Timestamp(hi, tz=timezone) - pd.Timedelta(minutes=EMBARGO_MINUTES)
        masks[split] = frame.measured_at.between(pd.Timestamp(lo, tz=timezone), cut, inclusive="left").to_numpy()
        in_scope |= masks[split]

    is_classification = kind in {"complete", "partial"}
    baseline = _flag(frame, "classification_eligible" if is_classification else "regression_eligible")
    saved_label = _array(frame, ENTRY if is_classification else REGRESSION)
    stable = _stable_standard(window)
    current = history[:, 0]
    valid30, valid60 = _valid(window[1]), _valid(window[2])
    partial_candidate = np.zeros(len(frame), dtype=bool)
    population_label_known = np.zeros(len(frame), dtype=bool)
    if is_classification:
        from .partial import allowed_partial

        reached = (valid30 & (window[1][0] >= 90)) | (valid60 & (window[2][0] >= 90))
        population_label_known = (stable & (current < 90) & (reached | (valid30 & valid60))
                                  & np.isin(saved_label, (0, 1)) & (saved_label == reached))
        label_valid = population_label_known
        if kind == "partial":
            approved = in_scope & _flag(frame, "partial_history_usable")
            if (approved & ~matched).any():
                raise ValueError("부분 이력 플래그 행의 저장 lag와 관측이 다릅니다")
            partial_candidate = allowed_partial(frame, observed, matched, population_label_known)
    else:
        label_valid = (stable & valid60 & np.isfinite(saved_label)
                       & np.isclose(saved_label, window[2][0], atol=1e-9, rtol=0))

    eligible_complete = baseline & _flag(frame, "feature_valid") & complete & matched & label_valid
    inconsistent = in_scope & baseline & ~eligible_complete
    if inconsistent.any():
        raise ValueError(f"CO 적격 플래그와 실측 슬롯·기준치·라벨 불일치 {int(inconsistent.sum())}행")

    datasets, audit = {}, {}
    for split, period in masks.items():
        chosen = period & (eligible_complete | partial_candidate)
        rows = frame.loc[chosen, [*KEY, *FEATURE_COLUMNS,
                                  ENTRY if is_classification else REGRESSION]].copy()
        rows["history_cohort"] = np.where(partial_candidate[chosen], "partial", "complete")
        rows["observation_key"] = keys[chosen]
        rows = rows.sort_values(KEY).reset_index(drop=True)
        if not len(rows) and not is_taiwan:
            raise ValueError(f"{split}: CO 적격 데이터가 없습니다")
        audit[split] = {
            "population_rows": int(period.sum()), "complete_rows": int((period & eligible_complete).sum()),
            "partial_rows": int((period & partial_candidate).sum()),
            "partial_flag_rows": int((period & _flag(frame, "partial_history_usable")).sum()),
            "missing_initial_context_excluded_rows": 0,
        }
        if is_taiwan:
            audit[split]["excluded_no_valid_label"] = int((period & ~label_valid).sum())
            audit[split]["excluded_valid_label_but_ineligible"] = int((period & label_valid & ~chosen).sum())
        datasets[split] = {
            "X": rows[list(FEATURE_COLUMNS)], "y": rows[ENTRY if is_classification else REGRESSION],
            "rows": rows[[*KEY, "history_cohort"]],
        }
        if is_classification and not is_taiwan:
            dataset = datasets[split]
            catalog = _event_catalog(index, *bounds[split])
            population = frame.loc[period, KEY]
            population_labels = np.where(population_label_known[period], saved_label[period], -1)
            dataset.update(keys=rows.observation_key.to_numpy(), catalog=catalog,
                           population_sha256=signature(population, population_labels))
            audit[split].update(population_known_labels=int((period & population_label_known).sum()),
                                population_positive_rows=int((period & population_label_known & (saved_label == 1)).sum()))
    return datasets, audit



def prepare(model_id, path, input_uri=None):
    """대만을 학습 전용으로, 동일 국내 Snapshot을 평가 전용으로 구성한다."""
    from pathlib import Path

    from .config import ML_READY_MANIFEST, TAIWAN_PERIOD, TAIWAN_TIMEZONE

    path = Path(path)
    manifest_file = path / ML_READY_MANIFEST
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if (manifest.get("format_version") != 1 or manifest.get("source") != "tw_cems"
        or manifest.get("pollutant") != "co" or manifest.get("timezone") != TAIWAN_TIMEZONE
        or manifest.get("period_end_exclusive") != list(TAIWAN_PERIOD)
        or manifest.get("embargo_minutes") != EMBARGO_MINUTES):
        raise ValueError("대만 CO 생성 매니페스트 계약 불일치")
    import re

    records = manifest["files"]
    names = [record["name"] for record in records]
    if (not names or len(set(names)) != len(names)
        or not all(re.fullmatch(r"part-[0-9]+\.parquet", name) for name in names)
        or set(names) != {file.name for file in path.glob("*.parquet")}):
        raise ValueError("대만 CO Parquet 파일 목록 불일치")
    if input_uri and not manifest.get("source_provenance", {}).get("query_execution_id"):
        raise ValueError("SageMaker 입력에 Athena Silver 원천 계보가 필요합니다")

    xs, ys, seen = [], [], set()
    observed_rows = 0
    sums = {"complete_rows": 0, "partial_rows": 0}
    for record in records:
        file = path / record["name"]
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != record["sha256"]:
            raise ValueError(f"대만 CO Parquet 무결성 불일치: {file.name}")
        raw = pd.read_parquet(file, columns=list(LOAD_COLUMNS))
        if len(raw) != record["rows"] or raw.empty:
            raise ValueError(f"대만 CO Parquet 행 수 불일치: {file.name}")
        stacks = set(raw.stack_code.unique())
        if seen & stacks:
            raise ValueError("굴뚝 이력이 여러 Parquet에 분리되었습니다")
        seen.update(stacks)
        observed_rows += len(raw)
        ds, checks = prepare_frame(raw, model_id, periods={"train": TAIWAN_PERIOD},
                                   source="tw_cems", timezone=TAIWAN_TIMEZONE)
        for key in sums:
            sums[key] += checks["train"][key]
        if not ds["train"]["X"].empty:
            xs.append(ds["train"]["X"])
            ys.append(ds["train"]["y"])
    train_audit = manifest["model_audit"][model_id]
    if (not xs or observed_rows != manifest["ml_ready_rows"]
        or any(value != train_audit[key] for key, value in sums.items())
        or len(seen) != manifest["unique_stacks"]):
        raise ValueError("대만 CO 학습 행 부재 또는 적격 요약 불일치")
    train = {"X": pd.concat(xs, ignore_index=True), "y": pd.concat(ys, ignore_index=True)}
    if len(train["y"]) != train_audit["eligible_rows"]:
        raise ValueError("대만 CO 학습 적격 행 수 불일치")
    if model_id == "C6-C" and (train["y"].nunique() != 2 or train["y"].eq(1).sum() != train_audit["positive"]):
        raise ValueError("대만 CO 분류 양성·음성 계약 불일치")
    del xs, ys, ds, raw

    frame, provenance = _read_snapshot()
    evaluation, audit = prepare_frame(frame, model_id)
    return {"train": train, **evaluation}, {
        "athena_input": provenance, "timezone": TIMEZONE, "periods_end_exclusive": PERIODS,
        "embargo_minutes": EMBARGO_MINUTES, "audit": {"train": train_audit, **audit},
        "domestic_evaluation_periods": {k: PERIODS[k] for k in ("validation", "test")},
        "taiwan_input": {"s3_uri": input_uri, "build": manifest},
        "evaluation_source": "ktms", "test_role": "exploratory_previously_seen",
    }

