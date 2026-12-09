# Quickstart: 대시보드에 NOx·SOx 외 물질 5종 보여 주기

명령은 모두 **사람이** 실행한다(마이그레이션·backfill·배포). 에이전트는 질의·코드·시험까지 한다.
RDS 연결은 012와 같다: 다른 창에서 `ssh -i tms-bastion.pem -L 5433:<db_host>:5432 ec2-user@bastion.smokestack-guard.store` 후 `psql -h localhost -p 5433 …`.

## 1. 기준선 재기 (바꾸기 전, spec FR-001)

```sql
-- 1-1 표·인덱스 크기
SELECT c.relname,
       pg_size_pretty(pg_relation_size(c.oid))        AS heap,
       pg_size_pretty(pg_indexes_size(c.oid))         AS indexes,
       pg_size_pretty(pg_total_relation_size(c.oid))  AS total,
       c.reltuples::bigint                            AS est_rows
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'obs' AND c.relkind = 'r'
ORDER BY pg_total_relation_size(c.oid) DESC;

-- 1-2 DB 전체와 큰 표 10개(ml 포함)
SELECT pg_size_pretty(pg_database_size(current_database())) AS db_total;
SELECT n.nspname || '.' || c.relname AS rel, pg_size_pretty(pg_total_relation_size(c.oid)) AS total
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND n.nspname NOT IN ('pg_catalog','information_schema')
ORDER BY pg_total_relation_size(c.oid) DESC LIMIT 10;

-- 1-3 관측 기간·물질별 행 수
SELECT item, count(*), min(measured_at), max(measured_at) FROM obs.measurement_30m GROUP BY item;

-- 1-4 전국 하루 조회 실행 계획 (API와 같은 조건)
EXPLAIN (ANALYZE, BUFFERS)
SELECT m.stack_key, m.item, m.measured_at, m.value, m.limit_value, c.source_text, c.display_ko, m.status_code
FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
WHERE m.measured_at > (SELECT max(measured_at) FROM obs.measurement_30m) - interval '24 hours'
  AND m.measured_at <= (SELECT max(measured_at) FROM obs.measurement_30m);

-- 1-5 굴뚝 한 곳 1년 조회 실행 계획 (행이 많은 굴뚝 하나로)
EXPLAIN (ANALYZE, BUFFERS)
SELECT m.stack_key, m.item, m.measured_at, m.value, m.limit_value, c.source_text, c.display_ko, m.status_code
FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
WHERE m.stack_key = (SELECT stack_key FROM obs.measurement_30m GROUP BY stack_key ORDER BY count(*) DESC LIMIT 1)
  AND m.measured_at >= now()::timestamp - interval '366 days';
```

- 디스크 여유: CloudWatch `AWS/RDS` `FreeStorageSpace`(DB 식별자 `tms-…`) 최근 값.
- API 응답: 브라우저 개발자 도구 네트워크 탭에서 `/api/day`, `/api/series?stack=…` 크기(전송·압축 해제)와 시간.
- 결과를 research R7에 적는다. **예상 사용률 > 70%면 멈추고 정한다.**

## 2. API 배포 (물질 골라 읽기)

- 코드: `services/dashboard-api` 시험 통과 후 PR → 배포(기존 CI).
- 확인: `/api/day` 응답이 배포 전과 같다. `/api/series?stack=<키>`에 `measured_items` 칸이 생겼다(아직 `["nox","sox"]` 안쪽).
- `items=pm10` → 400 `bad_item`.

## 3. 마이그레이션 016

```bash
cd services/dashboard-load
python run_dashboard_load.py migrate --dry-run   # 016_extra_items.sql 한 개
python run_dashboard_load.py migrate
```

확인: `INSERT … item = 'tsp'` 시험 행이 들어가고(롤백), `'pm10'`은 거부된다.

## 4. 적재 넓히기

- `dashboard-load` 패키지 배포(Terraform `tms-dashboard-load` plan → apply, 코드 해시만 바뀌어야 함).
- 다음 30분 회차 뒤: `SELECT item, count(*) FROM obs.measurement_30m WHERE loaded_at > now() - interval '1 hour' GROUP BY item;` → 7개 물질.
- `python run_dashboard_load.py status` → 실행 시간이 기준선 대비 기록.

## 5. backfill (2026-10-30 ~ 어제)

```bash
python run_dashboard_load.py backfill --from 2026-10-30 --to <어제> --dry-run
python run_dashboard_load.py backfill --from 2026-10-30 --to <어제>
```

대조(SC-007) — Athena(`tms-eda`)와 RDS에서 같은 기간 물질별 행 수:

```sql
-- Athena
SELECT item, count(*) FROM tms_silver2.ktms
WHERE ts_kst >= TIMESTAMP '2026-12-01 00:00:00' AND ts_kst < TIMESTAMP '2026-12-08 00:00:00'
GROUP BY item ORDER BY item;
-- RDS
SELECT item, count(*) FROM obs.measurement_30m
WHERE measured_at >= '2026-12-01' AND measured_at < '2026-12-08'
GROUP BY item ORDER BY item;
```

- 차이가 있으면 RDS에 굴뚝 키가 없는 행(사업장 미연결)인지 먼저 본다. 012와 같은 기준으로 센다.
- backfill 뒤 §1을 다시 돌려 전·후 크기를 research R7에 적는다.

## 6. 화면 (v3)

- AI Studio 프롬프트로 구현 → 시험·빌드 → 배포.
- 확인(SC-001): 먼지·HCl·CO·NH3·HF를 재는 굴뚝 1곳씩 화면 값 = RDS 같은 시각 값 = Silver 같은 시각 값.
- 확인(SC-003): 관제 요약 패널·경고 목록 숫자가 배포 전후 같은 시각에서 같다.
