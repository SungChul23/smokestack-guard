"""팀 운영 현황판 뷰 (spec 020, migrations/011_ops_views.sql). 가짜 행만 쓴다(실제 사업장명 없음).

시드는 15:30 칸 하나에 채점의 모든 경우를 한 행씩 둔다.

| 굴뚝 | 항목 | 기준 비율 | 규칙 | 확률·진입 예측 | +30·+60분 실제 | 채점 / 커버리지 |
|---|---|---|---|---|---|---|
| s|A|1 | nox | 80 | current_warn | 0.80·1 | 91·85 | 잡음 |
| s|B|1 | nox | 70 | current_caution | 0.20·0 | 80·95 | 놓침 |
| s|C|1 | nox | 60 | normal | 0.50·1 | 70·65 | 헛경보 |
| s|D|1 | nox | 30 | normal | 0.01·0 | 30·31 | 미진입 맞춤 |
| s|E|1 | nox | 40 | normal | 0.01·0 | 41·(없음) | 채점 불가 |
| s|F|1 | nox | (없음) | status_not_ok | — | 150·140 | 못 봄(상태 이상) |
| s|G|1 | nox | 78 | insufficient_history | — | 88·123 | 못 봄(이력 부족) |
| s|H|1 | nox | 95 | current_danger | — | 96·97 | 이미 90 이상 → 커버리지 제외 |
| s|I|1 | nox | 50 | normal | — | 92·80 | 못 봄(모델 없음) |
| s|J|1 | sox | 20 | normal | 0.3184·1 | 20·20 | 헛경보 (임계 근처, 응답의 진입 예측을 따름) |
"""
from __future__ import annotations

import pytest

T = "2026-12-01 15:30:00"
RUN = "20261201T1530-test"

# (stack_key, item, ratio, stage, rule, prob, pred, a30, a60)
SEED = [
    ("s|A|1", "nox", 80.0, "경고", "current_warn", 0.80, 1, 91.0, 85.0),
    ("s|B|1", "nox", 70.0, "주의", "current_caution", 0.20, 0, 80.0, 95.0),
    ("s|C|1", "nox", 60.0, "정상", "normal", 0.50, 1, 70.0, 65.0),
    ("s|D|1", "nox", 30.0, "정상", "normal", 0.01, 0, 30.0, 31.0),
    ("s|E|1", "nox", 40.0, "정상", "normal", 0.01, 0, 41.0, None),
    ("s|F|1", "nox", None, "판단 보류", "status_not_ok", None, None, 150.0, 140.0),
    ("s|G|1", "nox", 78.0, "판단 보류", "insufficient_history", None, None, 88.0, 123.0),
    ("s|H|1", "nox", 95.0, "위험", "current_danger", None, None, 96.0, 97.0),
    ("s|I|1", "nox", 50.0, "정상", "normal", None, None, 92.0, 80.0),
    ("s|J|1", "sox", 20.0, "정상", "normal", 0.3184, 1, 20.0, 20.0),
]
MODEL = {"nox": ("nox_clf", "N4.1-C", 0.3894394338130951), "sox": ("sox_clf", "S3-C", 0.3183271884918213)}


@pytest.fixture
def ops_seed(pg):
    """15:30 칸 한 회차: ml.run 1행, ml.decision 10행, ml.prediction 6행, obs +30·+60분 관측."""
    pg.run(
        "INSERT INTO ml.run (run_id, as_of, source_changed_at, started_at, finished_at, n_targets, n_eligible,"
        " stage_counts, slots, rules_version, result) VALUES (:r, CAST(:t AS timestamp),"
        " '2026-12-01 07:40+00', '2026-12-01 07:59:24+00', '2026-12-01 08:02:12+00', 10, 6,"
        " CAST(:sc AS jsonb), CAST(:sl AS jsonb), 'v1', 'ok')",
        r=RUN, t=T,
        sc='{"판단 보류": 2, "정상": 5, "주의": 1, "경고": 1, "위험": 1}',
        sl='{"nox_clf": {"status": "ok", "ms": 24802, "rows": 5, "model_id": "N4.1-C"},'
           ' "sox_clf": {"status": "ok", "ms": 30309, "rows": 1, "model_id": "S3-C"}}',
    )
    for key, item, ratio, stage, rule, prob, pred, a30, a60 in SEED:
        slot, model_id, thr = MODEL[item]
        model_ids = f'{{"{slot}": "{model_id}"}}' if prob is not None else "{}"
        pg.run(
            "INSERT INTO ml.decision (measured_at, stack_key, item, stage, rule, rules_version, ratio_pct,"
            " entry_prob_60m, model_ids, run_id, written_at) VALUES (CAST(:t AS timestamp), :k, :i, :st, :ru, 'v1',"
            " :ra, :p, CAST(:m AS jsonb), :r, now())",
            t=T, k=key, i=item, st=stage, ru=rule, ra=ratio, p=prob, m=model_ids, r=RUN,
        )
        if prob is not None:
            vals = f'{{"entry_prob_60m": {prob}, "entry_pred_60m": {pred}, "threshold": {thr}}}'
            pg.run(
                "INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, \"values\","
                " written_at) VALUES (CAST(:t AS timestamp), :k, :i, :s, :r, :m, CAST(:v AS jsonb), now())",
                t=T, k=key, i=item, s=slot, r=RUN, m=model_id, v=vals,
            )
        for minutes, actual in ((30, a30), (60, a60)):
            if actual is None:
                continue
            pg.run(
                "INSERT INTO obs.measurement_30m (stack_key, item, measured_at, value, limit_value, ratio_pct,"
                " status_code, load_path, loaded_at) VALUES (:k, :i, CAST(:t AS timestamp) + make_interval(mins => :m),"
                " :v, 100, :v, 0, 'recent', now())",
                k=key, i=item, t=T, m=minutes, v=actual,
            )
    return pg


def _rows(conn, sql, **kw):
    return conn.run(sql, **kw)


# --- 읽기 전용 계정 (SC-003) ---------------------------------------------------------------


def test_ops_reader_is_read_only(ops_seed):
    pg = ops_seed
    pg.run("SET ROLE tms_ops_reader")
    try:
        # 원본 테이블은 읽을 수도 쓸 수도 없다
        for sql in (
            "SELECT count(*) FROM ml.decision",
            ("INSERT INTO ml.run (run_id, started_at, finished_at, rules_version, result)"
             " VALUES ('x', now(), now(), 'x', 'ok')"),
            "CREATE TABLE ml.t (a int)",
        ):
            with pytest.raises(Exception):  # noqa: B017 - 권한 거부면 어떤 DB 오류든 된다(자동 커밋이라 다음 문장에 영향 없음)
                pg.run(sql)
        # 현황판 뷰는 읽을 수 있다
        assert _rows(pg, "SELECT count(*) FROM ml.v_ops_model_score")[0][0] > 0
    finally:
        pg.run("RESET ROLE")


def test_ops_reader_session_is_read_only():
    """새 로그인 세션의 기본값(ALTER ROLE … SET)은 마이그레이션 파일에 들어 있다."""
    from pathlib import Path

    sql = (Path(__file__).resolve().parent.parent / "migrations" / "011_ops_views.sql").read_text(encoding="utf-8")
    assert "ALTER ROLE tms_ops_reader SET default_transaction_read_only = on" in sql
    assert "PASSWORD" not in sql.upper().replace("비밀번호", "")  # 비밀번호 값을 파일에 쓰지 않는다


# --- 모델 탭 (US1) ---------------------------------------------------------------------------


def test_model_score_counts(ops_seed):
    rows = _rows(ops_seed, "SELECT slot, model_id, n_pred, tp, tn, fp, fn, unscored, reg_n, measured_date::text"
                 " FROM ml.v_ops_model_score ORDER BY slot")
    assert rows == [
        ["nox_clf", "N4.1-C", 5, 1, 1, 1, 1, 1, 0, "2026-12-01"],
        ["sox_clf", "S3-C", 1, 0, 0, 1, 0, 0, 0, "2026-12-01"],  # 임계 근처(0.3184)도 응답의 진입 예측을 따른다
    ]
    thr = _rows(ops_seed, "SELECT round(threshold::numeric, 4) FROM ml.v_ops_model_score WHERE slot = 'nox_clf'")
    assert str(thr[0][0]) == "0.3894"


def test_model_score_regression_error(ops_seed):
    # 회귀 슬롯이 채워지면 |예측 비율 − 60분 뒤 실제|를 더한다
    ops_seed.run(
        "INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, \"values\", written_at)"
        " VALUES (CAST(:t AS timestamp), 's|A|1', 'nox', 'nox_reg', :r, 'N-R', '{\"pred_ratio_60m\": 80}', now()),"
        "        (CAST(:t AS timestamp), 's|E|1', 'nox', 'nox_reg', :r, 'N-R', '{\"pred_ratio_60m\": 40}', now())",
        t=T, r=RUN,
    )
    row = _rows(ops_seed, "SELECT n_pred, reg_n, reg_abs_err_sum, tp + tn + fp + fn FROM ml.v_ops_model_score"
                " WHERE slot = 'nox_reg'")[0]
    assert row == [2, 1, 5.0, 0]  # s|A|1: |80 − 85| = 5, s|E|1은 60분 뒤 값이 없어 빠짐


def test_coverage_reasons(ops_seed):
    rows = _rows(ops_seed, "SELECT item, reason, n_entered, n_caught FROM ml.v_ops_coverage")
    assert {(r[0], r[1]): (r[2], r[3]) for r in rows} == {
        ("nox", "모델이 봄"): (2, 1),
        ("nox", "상태 이상"): (1, 0),
        ("nox", "이력 부족"): (1, 0),
        ("nox", "모델 없음"): (1, 0),
    }  # s|H|1(이미 95%)은 빠진다. sox는 실제 진입이 없어 행이 없다


def test_coverage_reason_v2_rule_names(ops_seed):
    """015: v2의 observation_invalid도 상태 이상으로 센다(v1 status_not_ok와 함께). AI 사전 경고는 사례의 rule로 거른다."""
    for key, rule, ratio, prob in (("s|K|1", "observation_invalid", None, None), ("s|L|1", "model_entry", 60.0, 0.7)):
        ops_seed.run(
            "INSERT INTO ml.decision (measured_at, stack_key, item, stage, rule, rules_version, ratio_pct,"
            " entry_prob_60m, model_ids, run_id, written_at) VALUES (CAST(:t AS timestamp), :k, 'nox', :st, :ru, 'v2',"
            " :ra, :p, '{}'::jsonb, :r, now())",
            t=T, k=key, st="판단 보류" if ratio is None else "경고", ru=rule, ra=ratio, p=prob, r=RUN,
        )
        if prob is not None:
            ops_seed.run(
                "INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, \"values\","
                " written_at) VALUES (CAST(:t AS timestamp), :k, 'nox', 'nox_clf', :r, 'N5.2-C',"
                " '{\"entry_prob_60m\": 0.7, \"entry_pred_60m\": 1}'::jsonb, now())",
                t=T, k=key, r=RUN,
            )
        ops_seed.run(
            "INSERT INTO obs.measurement_30m (stack_key, item, measured_at, value, limit_value, ratio_pct,"
            " status_code, load_path, loaded_at) VALUES (:k, 'nox', CAST(:t AS timestamp) + interval '30 minutes',"
            " 95, 100, 95, 0, 'recent', now())",
            k=key, t=T,
        )
    cov = {r[0]: (r[1], r[2]) for r in _rows(
        ops_seed, "SELECT reason, n_entered, n_caught FROM ml.v_ops_coverage WHERE item = 'nox'")}
    assert cov["상태 이상"] == (2, 0)  # s|F|1(v1) + s|K|1(v2)
    assert cov["모델이 봄"] == (3, 2)  # s|L|1 AI 사전 경고가 잡음으로 더해진다
    ai = _rows(ops_seed, "SELECT stack_key, case_type FROM ml.v_ops_cases WHERE rule = 'model_entry'")
    assert [tuple(r) for r in ai] == [("s|L|1", "잡음")]


def test_cases_types(ops_seed):
    rows = _rows(ops_seed, "SELECT stack_key, item, case_type, region, facility, stack_no, model_id, slot,"
                 " actual_ratio_30m, actual_ratio_60m FROM ml.v_ops_cases ORDER BY stack_key")
    got = {r[0]: r[2] for r in rows}
    assert got == {"s|A|1": "잡음", "s|B|1": "놓침", "s|C|1": "헛경보", "s|F|1": "못 봄", "s|G|1": "못 봄",
                   "s|I|1": "못 봄", "s|J|1": "헛경보"}  # D(미진입 맞춤)·E(채점 불가)·H(이미 90 이상)는 없다
    a = next(r for r in rows if r[0] == "s|A|1")
    assert a[3:10] == ["s", "A", "1", "N4.1-C", "nox_clf", 91.0, 85.0]
    f = next(r for r in rows if r[0] == "s|F|1")
    assert f[6] is None and f[7] is None  # 못 봄은 모델·슬롯이 없다


# --- 플랫폼 탭 (US2) -------------------------------------------------------------------------


def test_stage_and_run(ops_seed):
    stages = dict(_rows(ops_seed, "SELECT stage, sum(n)::int FROM ml.v_ops_stage GROUP BY stage"))
    assert stages == {"경고": 1, "주의": 1, "정상": 5, "위험": 1, "판단 보류": 2}
    run = _rows(ops_seed, "SELECT run_id, run_date::text, started_at::text, duration_s, invoke_ms, n_slots_ok,"
                " n_targets, n_eligible, n_hold, result, rules_version FROM ml.v_ops_run")[0]
    assert run == [RUN, "2026-12-01", "2026-12-01 16:59:24", 168.0, 55111, 2, 10, 6, 2, "ok", "v1"]


# --- 읽기 계정 비밀번호 명령 (run_dashboard_load.py ops-reader-password) ---------------------


class _FakeSM:
    def __init__(self):
        self.puts = []

    def put_secret_value(self, SecretId, SecretString):
        self.puts.append((SecretId, SecretString))
        return {"VersionId": "v-test"}


def test_ops_reader_password_sets_db_and_secret(pg, capsys):
    import json

    import run_dashboard_load as cli

    pw = cli.new_password()
    assert len(pw) == 32 and pw.isalnum()
    sm = _FakeSM()
    assert cli.set_ops_reader_password(pg, sm, pw) == "v-test"
    # DB 계정에 비밀번호가 들어가 로그인할 수 있다
    assert pg.run("SELECT rolpassword IS NOT NULL FROM pg_authid WHERE rolname = 'tms_ops_reader'")[0][0]
    secret_id, body = sm.puts[0]
    assert secret_id == "tms/ops-dashboard/db-reader"
    assert json.loads(body) == {"username": "tms_ops_reader", "password": pw}
    assert pw not in capsys.readouterr().out  # 값은 출력하지 않는다


def test_ops_reader_password_rejects_unsafe_value(pg):
    import run_dashboard_load as cli

    with pytest.raises(ValueError):
        cli.set_ops_reader_password(pg, _FakeSM(), "abc'; DROP ROLE x; --")


def test_model_score_regression_extended(ops_seed):
    """013: 변화량 슬롯 저장 허용 + RMSE·편향·기준선·회귀 진입 채점."""
    ops_seed.run(
        "INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, \"values\", written_at)"
        " VALUES (CAST(:t AS timestamp), 's|A|1', 'nox', 'nox_delta_reg', :r, 'N-D', '{\"pred_ratio_60m\": 92}', now()),"
        "        (CAST(:t AS timestamp), 's|B|1', 'nox', 'nox_delta_reg', :r, 'N-D', '{\"pred_ratio_60m\": 70}', now()),"
        "        (CAST(:t AS timestamp), 's|C|1', 'nox', 'nox_delta_reg', :r, 'N-D', '{\"pred_ratio_60m\": 61}', now())",
        t=T, r=RUN,
    )
    row = _rows(ops_seed, "SELECT reg_n, reg_abs_err_sum, reg_sq_err_sum, reg_err_sum, reg_naive_abs_err_sum,"
                " reg_entry_tp, reg_entry_fp, reg_entry_fn, reg_entry_tn,"
                " reg_lbl_tp, reg_lbl_fp, reg_lbl_fn, reg_lbl_tn FROM ml.v_ops_model_score"
                " WHERE slot = 'nox_delta_reg'")[0]
    # 014: 회귀 진입 정답은 +60분 비율 ≥ 90. 보조(reg_lbl_*)는 분류 라벨(+30 또는 +60분 ≥ 90).
    # A: 92 vs 85 (+7, 기준선 |80−85|=5). +30분 91에만 진입하고 +60분 85 → 회귀 기준 헛경보, 분류 라벨 기준 잡음
    # B: 70 vs 95 (−25, 기준선 |70−95|=25). +60분 진입을 못 봄 → 둘 다 놓침
    # C: 61 vs 65 (−4, 기준선 |60−65|=5). 둘 다 아님 → 둘 다 맞춤
    assert row == [3, 36.0, 49.0 + 625.0 + 16.0, -22.0, 35.0, 0, 1, 1, 1, 1, 0, 1, 1]


def test_model_score_counts_unscored_and_mae_on_same_rows(ops_seed):
    """014: 채점 불가는 분류 슬롯만 세고, 회귀 MAE 분자는 reg_n과 같은 행(지금 비율·예측·+60분 값이 모두 있음)만 더한다."""
    ops_seed.run(
        "INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, \"values\", written_at)"
        " VALUES (CAST(:t AS timestamp), 's|E|1', 'nox', 'nox_reg', :r, 'N-R', '{\"pred_ratio_60m\": 40}', now()),"
        "        (CAST(:t AS timestamp), 's|F|1', 'nox', 'nox_reg', :r, 'N-R', '{\"pred_ratio_60m\": 100}', now()),"
        "        (CAST(:t AS timestamp), 's|D|1', 'nox', 'nox_reg', :r, 'N-R', '{\"pred_ratio_60m\": 33}', now())",
        t=T, r=RUN,
    )
    row = _rows(ops_seed, "SELECT unscored, reg_n, reg_abs_err_sum FROM ml.v_ops_model_score WHERE slot = 'nox_reg'")[0]
    # E: +60분 없음 → 회귀 채점 밖이고 분류도 아니라 채점 불가에 안 셈. F: 지금 비율 없음 → MAE에도 안 더함. D: |33−31| = 2
    assert row == [0, 1, 2.0]


def test_prediction_slot_check_rejects_unknown(ops_seed):
    with pytest.raises(Exception, match="prediction_slot_check"):
        ops_seed.run(
            "INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, \"values\", written_at)"
            " VALUES (CAST(:t AS timestamp), 's|A|1', 'nox', 'nox_other', :r, '{}', now())", t=T, r=RUN)
