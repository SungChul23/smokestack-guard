"""실제 PostgreSQL로 009 마이그레이션·저장 SQL·예측-실제 뷰 확인 (TEST_PG_PASSWORD 있을 때만).

로컬: docker run -d --name tms-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
"""
import os
import uuid
from pathlib import Path

import pytest

import common
import save

MIGRATIONS = Path(__file__).resolve().parents[2] / "dashboard-load" / "migrations"
RUN = "20261130T1000-abcdef12"
T = "2026-11-30T10:00:00"


@pytest.fixture
def pg():
    pw = os.environ.get("TEST_PG_PASSWORD")
    if not pw:
        pytest.skip("TEST_PG_PASSWORD가 없어 DB 테스트를 건너뛴다")
    import db

    params = {"host": os.environ.get("TEST_PG_HOST", "localhost"), "port": int(os.environ.get("TEST_PG_PORT", "55432")),
              "user": os.environ.get("TEST_PG_USER", "postgres"), "password": pw}
    name = f"t_{uuid.uuid4().hex[:12]}"
    admin = db.connect(**params, database="postgres", tls=False)
    admin.run(f"CREATE DATABASE {name}")
    conn = db.connect(**params, database=name, tls=False)
    db.migrate(conn, MIGRATIONS)
    try:
        yield conn
    finally:
        conn.close()
        admin.run(f"DROP DATABASE {name} WITH (FORCE)")
        admin.close()


def test_save_upserts_and_outcome_view(pg, fake_s3):
    rows = [{"stack_key": "서울|공장|1", "item": "nox", "measured_at": T, "stage": "주의", "rule": "current_caution",
             "rules_version": "v0", "ratio_pct": 75.0, "entry_prob_60m": None, "pred_ratio_60m": None, "model_ids": {}}]
    uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("decisions", RUN),
                          {"run_id": RUN, "as_of": T, "rules_version": "v0", "slots": {}, "rows": rows})
    event = {"run_id": RUN, "decisions_uri": uri, "started_at": "2026-11-30T01:05:00Z",
             "invoke": {"result": "skipped_no_model"}, "decide": {"stage_counts": {"주의": 1}}}
    save.handler(event, s3=fake_s3, conn=pg)
    save.handler(event, s3=fake_s3, conn=pg)
    assert pg.run("SELECT count(*) FROM ml.decision")[0][0] == 1
    assert pg.run("SELECT result, stage_counts FROM ml.run")[0] == ["skipped_no_model", {"주의": 1}]

    for minutes, ratio in ((30, 85.0), (60, 92.0)):
        pg.run("INSERT INTO obs.measurement_30m (stack_key, item, measured_at, ratio_pct, status_code, load_path, loaded_at)"
               " VALUES ('서울|공장|1', 'nox', CAST(:t AS timestamp) + make_interval(mins => :m), :r, 0, 'recent', now())",
               t=T, m=minutes, r=ratio)
    out = pg.run("SELECT actual_max_ratio_60m, actual_entry_60m, actual_ratio_60m FROM ml.v_decision_outcome")
    assert out == [[92.0, True, 92.0]]


def _save(pg, s3, run_id, as_of, stages):
    rows = [{"stack_key": f"서울|공장|{k}", "item": "nox", "measured_at": as_of, "stage": st, "rule": "r",
             "rules_version": "v0", "ratio_pct": 50.0, "entry_prob_60m": None, "pred_ratio_60m": None, "model_ids": {}}
            for k, st in stages.items()]
    uri = common.put_json(s3, common.RESULTS_BUCKET, common.gold_key("decisions", run_id),
                          {"run_id": run_id, "as_of": as_of, "rules_version": "v0", "slots": {}, "rows": rows})
    return save.handler({"run_id": run_id, "decisions_uri": uri, "started_at": "2026-11-30T01:05:00Z",
                         "invoke": {"result": "skipped_no_model"}, "decide": {}}, s3=s3, conn=pg)


def test_stage_rise_rules_on_real_sql(pg, fake_s3):
    _save(pg, fake_s3, "20261130T1000-a", "2026-11-30T10:00:00", {"1": "정상", "2": "경고", "3": "정상", "4": "주의"})
    _save(pg, fake_s3, "20261130T1030-a", "2026-11-30T10:30:00", {"1": "주의", "2": "주의", "3": "판단 보류", "4": "주의", "5": "위험"})
    out = _save(pg, fake_s3, "20261130T1100-a", "2026-11-30T11:00:00", {"1": "주의", "3": "위험", "4": "판단 보류"})
    # 1: 주의→주의 변화 없음 / 3: 보류 뒤 위험 → 보류 전 정상과 비교해 상승 / 4: 보류는 비교 안 함
    assert [(c["stack_key"][-1], c["prev_stage"], c["stage"]) for c in out["changed"]] == [("3", "정상", "위험")]
    again = _save(pg, fake_s3, "20261130T1100-b", "2026-11-30T11:00:00", {"1": "주의", "3": "위험", "4": "판단 보류"})
    assert again["changed"] == []  # 같은 기준 시각 다시 → 알림 한 번만
