# Data Model: 324 판정 결과 연결 (읽기만)

새 표는 없다. 019의 `ml` 스키마(마이그레이션 `services/dashboard-load/migrations/009_ml.sql`)를 읽는다.

## 읽는 칸

| 표 | 칸 | 쓰는 곳 |
|---|---|---|
| `ml.decision` | measured_at, stack_key, item, stage, rule, rules_version, ratio_pct, entry_prob_60m, pred_ratio_60m, model_ids | 판정 상태, 곧 넘을 곳, API |
| `ml.explanation` | measured_at, stack_key, item, slot, rank, feature, contribution, value | 근거 후보(view=cause) |
| `ml.run` | run_id, as_of, result, rules_version | 판정이 없을 때 이유 안내(마지막 실행 결과) |
| `obs.measurement_30m` | max(measured_at) | 판정 늦어짐 판단 |
| `ref.v_stack`·`ref.site` | stack_key, site_id, stack_code, 이름, 지역 | 범위·이름·화면 키 |

## 최신 판정 고르기

- 굴뚝 하나와 사업장: (stack_key, item)마다 `measured_at`이 가장 큰 행이다(`decision_stack` 색인).
- 곧 넘을 곳과 API: 물질마다 전체 최신 `measured_at` 하나를 정하고, 그 시각의 행만 본다.
  - 굴뚝마다 시각이 다르면 비교가 섞인다.
  - 그 시각에 판정이 없는 굴뚝은 목록에 없다.

## 단계 순서

`초과 > 위험 > 경고 > 주의 > 정상 > 판단 보류`(정렬용 숫자 5..0)이다. 판단 보류는 목록 맨 뒤에 두고, 곧 넘을 곳에서는 뺀다.

## 결과 모양 (ToolResult)

**decision_status, view=status**
- 행: 굴뚝 × 물질
  - 굴뚝, 물질, 단계, 판정 이유(문구), 지금 비율 %(실측), 진입 확률 %(모델 추정), 예측 비율 %(모델, 없으면 칸 숨김), 기준 시각
- summary: 규칙 버전, 모델 id, 늦어짐 여부

**decision_status, view=cause**
- 행: 굴뚝 × 물질 × 순위(최대 3)
  - 근거(문구), 값, 기여도 방향(높임·낮춤)
- summary
  - 단계, 판정 이유
  - 'basis': `'model_explanation'`
  - 'note': "원인 확정이 아니라 모델이 본 근거 후보"

**forecast**
- 행: 상위 N 굴뚝 × 물질
  - 굴뚝, 사업장, 지역, 물질, 단계, 진입 확률 %, 지금 비율 %
- summary: 기준 시각, 범위 안 주의 이상 수, 확률 기준값 이상 수, 기준값
