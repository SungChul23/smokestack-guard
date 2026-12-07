"""관측 키 기반으로 사건별 양성 학습 가중치를 정규화한다."""
import numpy as np
import pandas as pd

from .dataset import STRIDE, UNIT


def train_weights(train):
    positive = train["y"].to_numpy() == 1
    keys = train["keys"][positive]
    event_keys = train["catalog"]["events"]
    # 둘 다 존재하면 가장 가까운 미래 위험 진입을 선택한다.
    next30 = np.isin(keys + 1, event_keys)
    next60 = np.isin(keys + 2, event_keys)
    linked = next30 | next60
    chosen = np.where(next30[linked], keys[linked]+1, keys[linked]+2)
    event, inverse, counts = np.unique(chosen, return_inverse=True, return_counts=True)
    total_linked = int(linked.sum())
    if not total_linked:
        raise ValueError("연결된 Train 위험 진입 사건이 없습니다")
    mass = 5. * total_linked / len(event)
    new = np.full(len(keys), 5., dtype=float)
    new[linked] = mass / counts[inverse]
    weights = np.ones(len(positive), dtype=float)
    weights[positive] = new
    if not np.isclose(new.sum(), 5 * len(keys), atol=1e-8) or not np.allclose(
        np.bincount(inverse, weights=new[linked]), mass
    ):
        raise ValueError("사건별 또는 전체 양성 가중치 총량 불일치")
    row_stacks = train["rows"].loc[positive, "stack_code"].to_numpy()[linked]
    _, first_idx = np.unique(chosen, return_index=True)
    event_time = pd.to_datetime((event % STRIDE)*UNIT).tz_localize("Asia/Seoul")
    unique, frequency = np.unique(counts, return_counts=True)
    summary = {
        "rule": "first verified event at +30 or +60; unlinked positives keep weight 5",
        "negative_rows": int((~positive).sum()), "positive_rows": len(keys),
        "positive_weight_sum_before": 5 * len(keys), "positive_weight_sum_after": float(new.sum()),
        "unlinked_positive_rows": int((~linked).sum()), "unlinked_positive_weight": 5,
        "linked_positive_rows": total_linked, "linked_events": len(event),
        "events_with_both_slots_possible_rows_choose_30_first": int((next30 & next60).sum()),
        "rows_per_event_histogram": {str(k):int(v) for k,v in zip(unique,frequency)},
        "positive_weight_before": {"min":5,"median":5,"max":5},
        "positive_weight_after": {"min":float(new.min()),"median":float(np.median(new)),"max":float(new.max())},
        "event_contribution": [{"stack_code":str(stack),"event_at":t.isoformat(),"positive_rows":int(n),
                                "before":5*int(n),"after":mass}
                               for stack,t,n in zip(row_stacks[first_idx],event_time,counts)],
    }
    return weights, summary

