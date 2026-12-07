"""C4-C 시점 기준 CO 굴뚝별 장기 관측 Feature."""
import numpy as np
import pandas as pd

from .dataset import KEY, times

LONG_COLUMNS = (
    "ratio_24h_mean", "ratio_24h_max", "ratio_24h_std", "risk_entries_7d_per_valid_day",
    "ratio_7d_std", "hours_since_risk_entry", "ratio_minus_24h_mean",
    "coverage_24h", "coverage_7d",
)
CONTRACT = {
    "order": list(LONG_COLUMNS), "cadence_minutes": 30, "windows_slots": {"24h": 48, "7d": 336},
    "window": "includes current; exact clock grid within each stack and pollutant",
    "minimum_coverage": .5, "warmup": "full calendar window since the first available timestamp in that series",
    "standard_deviation_ddof": 0,
    "risk_entry": "previous exact 30-min valid same-standard ratio below 90 and current ratio at least 90",
    "risk_frequency_unit": "entries per 48 valid adjacent 30-min intervals; both points inside the 7d window",
    "last_entry": "latest verified entry at or before current, NaN when no prior entry is known",
    "coverage": "valid slots divided by nominal slots; NaN before warmup, never fills missing observations",
    "valid_slot": "finite ratio, measure, standard; positive standard",
    "order_and_time": "KST, observation available by scoring time; do not use late backfills in production scoring",
}


def build(frame):
    data = frame.loc[:, [*KEY, "ratio_pct", "measure_value", "standard_value"]].copy()
    data["measured_at"] = times(data["measured_at"])
    if data.duplicated(KEY).any():
        raise ValueError("장기 Feature 입력 키 중복")
    data = data.sort_values(KEY)
    pieces = []
    for _, group in data.groupby(["stack_code", "item_code"], sort=False):
        t = group.measured_at
        grid = pd.date_range(t.iloc[0], t.iloc[-1], freq="30min")
        observed = group.set_index("measured_at").reindex(grid)
        r = observed.ratio_pct
        s = observed.standard_value
        r = r.where(np.isfinite(r) & np.isfinite(observed.measure_value) & np.isfinite(s) & (s > 0))
        pairs = r.notna() & r.shift().notna() & s.eq(s.shift())
        entry = pairs & r.shift().lt(90) & r.ge(90)
        now = pd.Series(np.arange(len(grid)) * .5, index=grid)
        last_entry = now.where(entry).ffill()
        roll24 = r.rolling(48, min_periods=24)
        roll7 = r.rolling(336, min_periods=168)
        avg = roll24.mean()
        # 335 transitions cover the 336 samples, excluding the transition into the left boundary.
        pair_count = pairs.astype(float).rolling(335, min_periods=335).sum()
        entries = entry.astype(float).rolling(335, min_periods=335).sum()
        features = pd.DataFrame({
            "ratio_24h_mean": avg, "ratio_24h_max": roll24.max(), "ratio_24h_std": roll24.std(ddof=0),
            "risk_entries_7d_per_valid_day": (48 * entries / pair_count).where(pair_count >= 168),
            "ratio_7d_std": roll7.std(ddof=0), "hours_since_risk_entry": now-last_entry,
            "ratio_minus_24h_mean": r-avg,
            "coverage_24h": r.notna().astype(float).rolling(48, min_periods=48).mean(),
            "coverage_7d": r.notna().astype(float).rolling(336, min_periods=336).mean(),
        })
        ready24 = features.coverage_24h.ge(.5)
        ready7 = features.coverage_7d.ge(.5)
        features.loc[~ready24, ["ratio_24h_mean","ratio_24h_max","ratio_24h_std","ratio_minus_24h_mean"]] = np.nan
        features.loc[~ready7, ["ratio_7d_std","risk_entries_7d_per_valid_day"]] = np.nan
        aligned = features.loc[t, list(LONG_COLUMNS)].reset_index(drop=True)
        pieces.append(pd.concat([group[KEY].reset_index(drop=True), aligned], axis=1))
    return pd.concat(pieces, ignore_index=True).set_index(KEY)


def attach(frame, splits):
    features = build(frame)
    availability = {}
    for name, data in splits.items():
        keys = pd.MultiIndex.from_frame(data["rows"][KEY])
        positions = features.index.get_indexer(keys)
        if (positions < 0).any():
            raise ValueError("장기 Feature 조인 키 누락")
        extra = features.iloc[positions].set_axis(data["X"].index)
        data["X"] = data["X"].join(extra, validate="one_to_one")
        availability[name] = {column: int(extra[column].notna().sum()) for column in LONG_COLUMNS}
    return availability

