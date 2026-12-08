# Implementation Plan: AI 예측 화면 실데이터 연결

**Branch**: `117-a-ai-예측-화면-실데이터-연결-apiforecastslatest-v3-예측-화면-021` | **Date**: 2026-12-08 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/a-platform/021-forecast-api/spec.md`

## Summary

대시보드 API(`services/dashboard-api`)에 **A 담당 새 파일 `app/forecasts.py`**를 만들어 `GET /api/forecasts/latest`를 둔다. D의 `dashboard.py`는 고치지 않고 공용 함수(화면 키 `stack_keys`, 지역 줄임 `SHORT`·`sigungu_of`, 캐시 `_cached`, `_rows`, 로그인 `CurrentUser`, DB `Conn`)만 가져다 쓴다. `main.py`에는 라우터 한 줄만 더한다.

- **조회 5개, 모두 시각 한 점으로 거름**(research R2): 물질별 최신 시각 → 판정(`ml.decision`) → 분류 예측(`ml.prediction` 분류 슬롯) → 근거(`ml.explanation` 분류 슬롯 1~3위) → 직전 채점(60분 전 `ml.v_decision_outcome` + 그 시각 분류 예측). 사업장 정보는 기존 `SITE_SQL`·`STACK_SQL`. 합치기는 파이썬 사전.
- **같은 기준 시각이면 재사용**: 캐시 열쇠 = 물질별 최신 판정 시각(`/api/decisions`와 같은 방식, 1시간 TTL).
- **압축**: `main.py`에 이미 `GZipMiddleware(minimum_size=1000)`가 있다. 새로 할 것 없음.
- **화면(v3)**: 별도 저장소. `forecast/api.ts`를 실제 호출로, 준비 중·지연 상태, 미니 차트 6칸은 `/api/day`에서. AI Studio 프롬프트로 진행(quickstart §4).

## Technical Context

**Language/Version**: Python 3.11(대시보드 API 서버 컨테이너, 기존), SQL(PostgreSQL 16 RDS `tms-db`, 읽기만)

**Primary Dependencies**: FastAPI·psycopg 3(기존). 새 외부 패키지 없음

**Storage**: 읽기만. 019 `ml.decision`·`ml.prediction`·`ml.explanation`·`ml.run`·`ml.v_decision_outcome`, `ref.site`·`ref.v_stack`. 새 표·뷰·마이그레이션 없음

**Testing**: `services/dashboard-api/tests/test_forecasts.py`(pytest). 조립 함수는 DB 없이 행 튜플로 시험, 라우트는 기존 `test_dashboard.py`의 가짜 연결 방식(쿼리 문자열별 응답)으로 로그인·빈 결과·캐시를 시험. 기존 시험 전체 통과(SC-006)

**Target Platform**: AWS ap-northeast-2, 기존 `tms-api` ASG(EC2 + 컨테이너), ALB `/api/*` 경로

**Project Type**: web-service(읽기 라우트 하나) + 별도 저장소 웹 화면

**Performance Goals**: 새 회차 첫 요청 3초 이내, 같은 회차 0.5초 이내(SC-003). 압축 후 300KB 이하(SC-004)

**Constraints**:
- 판정을 다시 계산하지 않는다(FR-006). 원천 칸을 그대로 넘기고 null은 null로(FR-005)
- 큰 조인 금지(FR-013). 모든 조회가 기본 키 앞부분(`measured_at`)으로 거른다
- 기존 경로·파일(D의 `dashboard.py`) 변경 없음(FR-015)
- 응답 본문은 기록하지 않는다. 요약(행 수·빠진 굴뚝 수·계산 ms)만(FR-016)

**Scale/Scope**: 한 회차 약 4,000행(굴뚝 약 2,000 × NOx·SOx). 근거 약 12,000행. 사용자 수십 명 이하, 서버 1~2대

## Constitution Check

*GATE: Phase 0 전, Phase 1 뒤 다시 점검.*

| 원칙 | 판단 | 근거 |
|---|---|---|
| I. 수집 연속성 | ✅ | 수집·원본·추론 파이프라인을 건드리지 않는다. RDS 복사본을 읽기만 한다 |
| II. 비밀값 비공개 | ✅ | 새 비밀값 없음. DB 접속은 기존 IAM 인증 그대로 |
| III. 코드로 만들고 적용은 사람 | ✅ | 인프라 변경 없음(ALB `/api/*`, 서버, 권한 그대로). 배포는 기존 CI(사람이 머지) |
| III. 최소 권한 | ✅ | 새 권한 없음. API DB 역할 `tms_app`은 009에서 이미 `ml` 스키마 SELECT를 받았다(`ml.v_decision_outcome` 포함) |
| IV. 데이터 계약 우선 | ✅ | `contracts/forecasts-latest.md`가 응답 약속이다. 019 `ml.*` 계약은 읽기만 하고, 계약에 있는 칸만 읽는다(`values.threshold`·`values.entry_pred_60m`, `history_cohort`, `explanation.value_unit`) |
| V. 같은 조건의 정직한 비교 | ✅ | 직전 채점은 019·020과 **같은 정답 정의**(`actual_entry_60m`)와 같은 예측 정의(`entry_pred_60m = 1`)를 쓴다. 화면 숫자가 현황판 채점과 어긋나지 않는다 |
| VI. 설명 가능한 결과 | ✅ | 판정마다 규칙 이름·규칙 버전·모델 이름·근거를 함께 준다. 화면 숫자는 `ml.decision`과 대조한다(SC-001, quickstart §3) |
| 운영 제약: 비용 | ✅ | 새 리소스 없음. 30분에 한 번 조회 5개(수만 행) → RDS 부하·비용 변화 무시할 수준 |

**부여 권한**: 없음(기존 그대로).

## Project Structure

### Documentation (this feature)

```text
specs/a-platform/021-forecast-api/
├── spec.md
├── plan.md              # 이 파일
├── research.md          # 결정 R1~R8
├── data-model.md        # 원천 칸 → 응답 칸 매핑, 직전 채점 규칙
├── quickstart.md        # 로컬 시험·운영 확인·대조 SQL·v3 연결 프롬프트
├── contracts/
│   └── forecasts-latest.md   # GET /api/forecasts/latest 응답 계약
└── checklists/requirements.md
```

### Source Code (repository root)

```text
services/dashboard-api/
├── app/
│   ├── forecasts.py     # 새 파일 (A): 라우터 + SQL 상수 + 순수 조립 함수
│   ├── dashboard.py     # D. 변경 없음 (공용 함수만 import)
│   └── main.py          # include_router(forecasts.router) 한 줄
└── tests/
    └── test_forecasts.py  # 새 파일

(별도 저장소) smokestack-guard-web-v3/src/forecast/
├── api.ts               # 실제 호출 + 상태(미리보기·준비 중·지연·정상)
├── types.ts             # 응답 묶음 형식 추가
└── featureLabels.ts     # 피처 한글 이름표 (AI Studio)
```

**Structure Decision**: 기존 대시보드 API 서버에 파일 하나를 더한다. 새 서버·경로 규칙을 만들지 않아 인프라가 그대로다. A 담당 코드를 파일 단위로 나눠 D의 파일과 리뷰 경계가 겹치지 않게 한다.

## 구현 설계

### 요청 흐름

```text
GET /api/forecasts/latest  (CurrentUser: 회원만)
 ① LATEST: 물질별 max(measured_at) FROM ml.decision           → {nox: t1, sox: t2}  (decision_stack 인덱스 X, PK 앞부분)
    없음 → {"as_of": null, "generated_at": null, "rules_version": null, "forecasts": []}
 ② _cached("forecasts", (t1,t2), 3600, make)
    make():
      keys  = stack_keys(STACK_SQL)                 # 화면 키·굴뚝 번호 (D 함수)
      sites = SITE_INFO_SQL                         # stack_key → 사업장 id·이름·지역
      D = DECISION_SQL(items, times)                # 약 4,000행
      P = CLF_PRED_SQL(times)                       # 분류 슬롯: model_id, threshold, history_cohort
      E = SHAP_SQL(times)                           # 분류 슬롯 rank ≤ 3
      O = OUTCOME_SQL(items, times − 60분)          # 60분 전 판정의 실제 결과 + 그때 분류 예측
      R = RUN_SQL(run_ids)                          # generated_at = max(finished_at), rules_version
      → build_forecasts(D, P, E, O, keys, sites)    # 순수 함수, (stack_key,item) 사전으로 합침
 ③ log_activity 요약: rows, dropped_no_site, ms
```

### 조회 (research R2)

| 이름 | 거름 조건 | 쓰는 인덱스 | 행 수(회차당) |
|---|---|---|---|
| LATEST | `item` 별 `max(measured_at)` | `ml.decision` PK(`measured_at, stack_key, item`) 역순 스캔 — 기존 `/api/decisions`와 같은 SQL | 2 |
| DECISION | `(item, measured_at) IN unnest(...)` | PK 앞부분 | ~4,000 |
| CLF_PRED | `measured_at = ANY(times) AND slot IN ('nox_clf','sox_clf')` | PK 앞부분 | ~4,000 |
| SHAP | `measured_at = ANY(times) AND slot IN (...) AND rank <= 3` | PK 앞부분 | ~12,000 |
| OUTCOME | `o.measured_at = ANY(times−60분)` + 같은 시각 분류 예측 LEFT JOIN(PK 대 PK) | 뷰 내부 `obs.measurement_30m` PK 조인 | ~4,000 |
| RUN | `run_id = ANY(...)` | PK | 1~2 |

OUTCOME만 조인이 있지만 시각 한 점 안에서 PK끼리 붙는 1:1 조인이라 행이 늘지 않는다. 계획 확인은 quickstart §2의 `EXPLAIN`으로 한다.

### 응답 조립 규칙 (자세히는 data-model.md)

- 굴뚝 키(`stack_key`)가 화면 키 표(`stack_keys`)나 사업장 정보에 없으면 뺀다 → `dropped_no_site`로 센다.
- `site_id`는 `ref.site.site_id`, `stack_no`는 화면 키의 굴뚝 번호(겹치면 `-2` 붙은 그대로) → v3 `findStackForecastPair(site_id, stack_no)`가 그대로 짝을 찾는다.
- `region` = `SHORT[시도] + " " + sigungu_of(주소, 시군구)`(v3 샘플 "울산 울주군" 모양).
- `measured_at`은 KST ISO 문자열(`2026-12-08T16:30:00`). 응답 묶음의 `as_of`도 같은 형식.
- 정렬: 단계 위험도(초과→위험→경고→주의→정상→판단 보류) → 지금 비율 내림차순 → 화면 키. 화면이 다시 정렬해도 되지만 기본 순서를 준다.

### 화면 (v3, 별도 저장소)

quickstart §4의 AI Studio 프롬프트로 한다. 요점: 운영이면 `${API_BASE}/api/forecasts/latest`를 토큰과 함께 부르고, 실패·빈 결과 → "AI 예측 준비 중"(샘플 금지), `generated_at`이 70분 넘으면(없으면 `as_of` 150분) "AI 예측 지연", 미니 차트 6칸은 `/api/day`의 같은 화면 키에서 잘라 넣음, SOx도 예상 비율 표시 + "참고값" 설명.

## Complexity Tracking

없음.
