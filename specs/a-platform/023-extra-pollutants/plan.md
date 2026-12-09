# Implementation Plan: 대시보드에 NOx·SOx 외 물질 5종 보여 주기

**Branch**: `132-a-대시보드에-noxsox-외-물질-5종먼지hclconh3hf-보여-주기` | **Date**: 2026-12-09 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/a-platform/023-extra-pollutants/spec.md`

## Summary

Silver의 7개 물질을 RDS 관측 표까지 적재하고, API는 **물질을 골라 읽게** 바꿔 관제 화면(NOx·SOx)은 그대로 두고 굴뚝을 열 때만 추가 물질을 준다.

- **먼저 재기**(quickstart §1): 관측 표·인덱스 크기, 디스크 여유, 전국 하루·굴뚝 1년 조회 실행 계획. 사람이 배스천에서 실행한다.
- **API 먼저**(research R1~R4): `dashboard.py`(D 파일)를 최소로 고친다.
  - 전국 하루 질의에 `item = ANY(['nox','sox'])`를 넣는다.
  - `/api/series`에 선택 인자 `items`(기본 `nox,sox`)와 응답 칸 `measured_items`를 더한다.
  - 기본 키 앞부분(`stack_key`, `item`)으로 읽어 조인 부담이 없다.
- **마이그레이션 `016`**: `obs.measurement_30m.item` 제약을 7개로 넓힌다. 키·인덱스는 그대로 둔다(측정 결과로만 조정).
- **적재**: `load.py` `ITEMS`를 7개로 늘린다. 일일 요약은 이미 물질별 `GROUP BY`라 그대로다. backfill은 2026-10-30부터 다시 한다(research R5).
- **화면(v3)**: 굴뚝 상세·추세 분석에 물질 선택을 둔다. AI Studio 프롬프트로 진행한다.
- **에이전트**: 물질 조건이 없는 질의 2개를 D에게 공유한다(research R6). 코드는 고치지 않는다.
- **RDS 저장 공간**: 자동 확장 상한을 50GB에서 100GB로 올린다(`infra/stacks/tms-database`, research R7). 할당 20GB는 그대로 둔다. `ml.*`가 하루 0.5~0.7GB씩 늘고 관측도 +1.3GB가 되기 때문이다.

## Technical Context

**Language/Version**: Python 3.11(대시보드 API 컨테이너, 적재 Lambda), SQL(PostgreSQL 16 RDS `tms-db`), TypeScript(v3 화면, 별도 저장소)

**Primary Dependencies**: 기존 그대로(FastAPI·psycopg 3, pandas·pg8000, C의 `smokestack_guard.silver.ktms`). 새 외부 패키지 없음

**Storage**: RDS `obs.measurement_30m`(제약만 변경), `obs.daily_*_summary`(행만 증가). 새 표 없음. 정본은 S3 Silver `tms_silver2.ktms`

**Testing**:
- `services/dashboard-api/tests/test_dashboard.py`
  - 전국 하루 SQL에 물질 조건이 있는지
  - `items` 인자 해석: 기본값, 정렬, 400
  - `measured_items` 계산
  - 캐시 키에 물질 목록이 들어가는지
- `services/dashboard-load/tests/`
  - `prepare_rows`가 7개 물질을 남기고 그 밖의 물질은 버리는지
  - 016 마이그레이션 파일이 목록에 오르는지
- 기존 시험 전체 통과

**Target Platform**: AWS ap-northeast-2. 기존 `tms-api` ASG, 기존 `tms-dashboard-load` Lambda·상태 머신

**Project Type**: web-service 변경 + 적재 Lambda 변경 + DB 마이그레이션 + 별도 저장소 화면

**Performance Goals**:
- 전국 하루 응답 크기는 기준선 ±10%, 시간은 기준선 이하(SC-002)
- 물질 바꾸기 1초 이내(SC-004)
- 30분 적재는 다음 회차 전에 끝남(SC-006)

**Constraints**:
- NOx·SOx 집계·판정이 바뀌면 안 된다.
- 측정값이 없는 칸은 null + 상태 번호로 둔다.
- 마이그레이션·backfill·apply는 사람이 한다.

**Scale/Scope**:
- 관측 행 약 1.66배: 하루 약 19만 행에서 31만 행으로 늘어난다.
- backfill 약 41일
- 추가 물질 굴뚝 수: 먼지 1,178 · HCl 982 · CO 509 · NH3 16 · HF 9

## Constitution Check

| 원칙 | 판단 | 근거 |
|---|---|---|
| I. 수집 연속성 | 통과 | 수집·Bronze를 건드리지 않는다. 적재는 원본을 읽기만 한다 |
| II. 비밀값 | 통과 | 새 비밀값 없음. 측정 질의·문서에 접속 정보 값을 쓰지 않는다 |
| III. 적용은 사람이 | 통과 | 마이그레이션·backfill·Lambda 배포(`terraform apply`)는 사람. 새 AWS 리소스·IAM 권한 없음. RDS 자동 확장 상한만 50 → 100GB(`tms-database` plan에서 in-place 수정인지 확인). **비용**: 관측 증가 +1.3GB와 자동 확장으로 늘어나는 GB만큼(gp3 GB당 월 약 $0.13). 새 리소스 없음 |
| IV. 데이터 계약 | 통과 | Silver 계약(C)을 그대로 읽는다. 대시보드 API 응답은 기존 모양에 칸 1개(`measured_items`)와 선택 인자 1개를 더한다(옛 화면 안전). 계약 문서 `contracts/series-api.md` |
| V. 정직한 비교 | 해당 없음 | 규칙·모델 비교 없음. ML 채점 뷰는 물질로 조인해 영향 없음(research R1) |
| VI. 설명 가능 | 통과 | 화면 값은 RDS·Silver 같은 시각 값과 대조(SC-001). backfill 행 수 대조(SC-007) |

**D 파일 수정**: `dashboard.py`는 D 담당이다. 고치는 범위는 다음 세 가지로 한정하고, PR에서 D 리뷰를 받는다.
- 질의 두 개에 물질 조건 추가
- `series`의 인자·캐시 키
- `measured_items` 조회 하나

## Project Structure

### Documentation (this feature)

```text
specs/a-platform/023-extra-pollutants/
├── spec.md
├── plan.md              # 이 파일
├── research.md          # R1~R8 (R7 용량·성능 기준선 12-09 측정)
├── data-model.md
├── quickstart.md        # 측정 질의·배포 순서·대조
├── contracts/
│   └── series-api.md
└── checklists/requirements.md
```

### Source Code (repository root)

```text
services/dashboard-api/
├── app/dashboard.py            # ITEMS 분리(주 물질 2 / 전체 7), DAY_SQL·SERIES_SQL 물질 조건, series items 인자, measured_items
└── tests/test_dashboard.py     # 시험 추가

services/dashboard-load/
├── load.py                     # ITEMS 7개
├── migrations/016_extra_items.sql   # item 제약 7개
└── tests/                      # prepare_rows·migrate 시험

(별도 저장소) smokestack-guard-web-v3/
└── src/…                       # 물질 선택·이름표 — AI Studio 프롬프트로
```

**Structure Decision**: 새 파일은 마이그레이션 하나다. API는 새 라우트를 만들지 않고 기존 `/api/series`를 넓힌다(research R3). 물질 목록 상수는 적재·API·마이그레이션 세 곳에 같은 값으로 두고, 시험이 Silver `ITEMS`와 같은지 확인한다.

## 배포 순서 (spec FR-021)

1. 측정(quickstart §1, 12-09 완료: 예상 약 50%). RDS 자동 확장 상한 100GB `terraform apply`(사람)
2. API 배포. `/api/day` 응답이 같고 `/api/series`에 `measured_items`가 생긴다.
3. 마이그레이션 016
4. 적재 Lambda 배포(7개 물질)
5. backfill 2026-10-30 ~ 어제, 행 수 대조
6. 다시 측정해 research R7에 기록
7. 화면(v3)
8. D에게 에이전트 질의 2개 공유(이슈 #132 댓글)

각 단계를 따로 배포해도 깨지지 않는다.
- 2번만 있으면: 추가 물질 행이 없어 `measured_items`는 NOx·SOx 안쪽만 나온다.
- 3·4번만 있고 2번이 없으면: 관제 화면 질의가 늘어난 행을 읽는다. 그래서 2번이 먼저다.

### 인프라

```text
infra/stacks/tms-database/main.tf   # max_allocated_storage 50 → 100
```

## Complexity Tracking

없음. 새 리소스·새 라우트·새 표가 없다.
