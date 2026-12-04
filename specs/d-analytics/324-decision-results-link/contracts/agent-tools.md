# 계약: 에이전트 도구 decision_status · forecast

## decision_status (기존 이름, 칸 확장)

| 칸 | 값 | 기본 |
|---|---|---|
| scope | stack_named · site_named · stack_selected · site_selected | 이름이 있으면 named, 없으면 화면 선택(다른 굴뚝 도구와 같은 규칙) |
| name | 굴뚝·사업장 이름 | - |
| pollutant | nox · sox (그 밖의 물질은 '판정 없음' 안내) | 비우면 NOx·SOx 둘 다 |
| view | status(판정 상태) · cause(근거 후보) | status |

- 결과 상태
  - ok: 판정 있음
  - empty: 그 대상에 판정이 하나도 없음. 마지막 실행 결과를 안내에 넣는다
  - needs_input: 이름이 모호함. 기존 후보 고르기를 쓴다
- 문장(코드가 쓴다), view=status 예
  > 가나에너지(주) 굴뚝 1 · NOx 판정: **경고** (지금 비율이 기준의 80% 이상)
  > 지금 비율 83%(실측) · 60분 안 기준 90% 진입 확률 64%(모델 추정, 참고)
  > 기준 시각 2026-12-03 20:30 · 규칙 v1
- view=cause 예
  > 판정 이유: 지금 비율이 기준의 80% 이상(규칙)
  > 모델이 본 근거 후보(원인 확정 아님): ① 최근 3시간 최고 비율 95% ② 최근 3시간 비율 기울기 상승 ③ 지금 비율 83%
- 늦어짐(R4): "판정이 최신 측정보다 N분 늦습니다(실행이 멈췄을 수 있음)."
- 판단 보류: 이유 문구(상태 이상, 이력 부족)

## forecast (새 도구)

| 칸 | 값 | 기본 |
|---|---|---|
| scope | national · region · favorites · site_named · site_selected | national(화면에서 사업장을 골랐으면 그 사업장) |
| region | 지역 이름 | - |
| name | 사업장 이름 | - |
| pollutant | nox · sox | nox |
| top_n | 1~30 | 10 |

- 문장 예
  > 2026-12-03 20:30 기준 전국 NOx: 주의 이상 153곳, 진입 확률 50% 이상 812곳(모델 추정, 참고). 단계·확률 높은 순 10곳입니다.
- 정렬: 단계 순서(초과→주의) 내림차순, 진입 확률 내림차순(null은 뒤), 지금 비율 내림차순
- 판단 보류·정상이면서 확률이 null인 행은 목록에서 뺀다

## 카드

| 카드 | 상태 | 도구 |
|---|---|---|
| `decision`(새, '판정 상태') | ready | decision_status view=status |
| `alert_cause`('경고 원인') | waiting → ready | decision_status view=cause |
| `forecast`('곧 넘을 곳(예측)') | waiting → ready | forecast |

## 꼬리물기

- decision(단계가 주의 이상) → alert_cause(같은 대상)
- forecast(행 있음) → decision(1위 굴뚝)
- alert_cause → trend(같은 굴뚝, 최근 24시간)

## 프롬프트

규칙 11을 고친다.
- 판정 상태, AI 경고, 왜 경고인지는 decision_status다(근거는 view=cause).
- '곧 넘을 곳', '위험해질 곳'은 forecast다.
- 기준을 지금 넘었거나 근접한 목록은 attention이다(실측).
