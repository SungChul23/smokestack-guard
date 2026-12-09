# Data Model: 대시보드에 NOx·SOx 외 물질 5종 보여 주기

표를 새로 만들지 않는다. 기존 표가 받는 물질 값만 넓힌다.

## 1. 물질 (고정 목록 7개, 순서 고정)

| 코드 | 화면 이름 | 주 물질 | 단위(확인 전 추정) |
|---|---|---|---|
| `nox` | 질소산화물 NOx | ✔ | ppm |
| `sox` | 황산화물 SOx | ✔ | ppm |
| `tsp` | 먼지 | | mg/Sm³ |
| `hcl` | 염화수소 HCl | | ppm |
| `co` | 일산화탄소 CO | | ppm |
| `nh3` | 암모니아 NH3 | | ppm |
| `hf` | 불화수소 HF | | ppm |

- 코드는 Silver(`smokestack_guard.silver.ktms.ITEMS`)와 같다. 순서도 같다(화면 정렬에 쓴다).
- 주 물질(NOx·SOx)만 관제 단계 칸·경고·AI 사전 예측·전국 집계에 쓴다.
- 이 목록은 적재(`load.py`), API(`dashboard.py`), 마이그레이션 제약 세 곳에 같은 값으로 둔다. 화면은 API가 준 이름을 쓴다.

## 2. `obs.measurement_30m` (관측 30분 칸)

| 칼럼 | 바뀜 |
|---|---|
| `item` | 제약 `IN ('nox','sox')` → 위 7개 |
| 나머지(`value`·`limit_value`·`ratio_pct`·`status_code`·`load_path`·`loaded_at`) | 그대로. 값이 없는 칸은 null + 상태 번호 |
| 기본 키 `(stack_key, item, measured_at)` | 그대로 |
| 인덱스 `measured_at`, `loaded_at` | 그대로(측정 뒤 `(measured_at, item)` 검토, research R2) |

- 굴뚝이 재지 않는 물질(기준값 없음, `not_monitored`)도 Silver가 주는 대로 행이 생긴다. 지금 NOx·SOx도 같다.

## 3. `obs.daily_stack_summary`, `obs.daily_national_summary`

- 구조 그대로. 물질별로 계산하므로 물질 7개 행이 생긴다.
- 전국 요약은 물질별 행이라 NOx·SOx 행의 값은 바뀌지 않는다.

## 4. 굴뚝별 재는 물질 (API 응답 안에서만 계산, 저장하지 않음)

- 정의: 그 굴뚝에 **최근 30일 안에 기준값(`limit_value`)이 있는 행이 하나라도 있는** 물질.
- 굴뚝을 열 때(`/api/series`) 계산해 응답에 붙이고, 최신 시각이 같으면 캐시한다.
