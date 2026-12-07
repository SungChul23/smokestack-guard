# Quickstart: 324 확인

## 시험 (모델 호출 없음)

```bash
# services/dashboard-agent — 시험용 PostgreSQL(55433)
TEST_PG_PASSWORD=probe TEST_PG_PORT=55433 .venv/Scripts/python -m pytest tests/test_decisions.py -q
# 전체
TEST_PG_PASSWORD=probe TEST_PG_PORT=55433 .venv/Scripts/python -m pytest -q
# services/dashboard-api
python -m pytest tests/test_dashboard.py -q
```

볼 것:
- 판정 상태: 단계, 이유 문구, 실측과 예측 구분, 기준 시각, 규칙 버전
- 근거 후보: 3줄, 문구 변환, '근거 후보' 표시, 모르는 피처 이름은 그대로
- 곧 넘을 곳: 순서, 범위, 개수 요약
- 빈 칸 조합(확률·예측·설명 없음), 판정 없음, 늦어짐 안내
- `/api/decisions`: 화면 키, null 유지, 로그인 필수

## 로컬 화면 (브릿지, 비용 0)

바탕화면 `start_agent_local.ps1`로 띄운다. 로컬 DB에 `ml` 행이 없으면 '아직 판정 결과가 없다'가 나와야 한다.

## 운영 확인 (배포 뒤, 사람이)

- 카드 '판정 상태'에서 굴뚝 하나를 고르고, '경고 원인'과 '곧 넘을 곳(예측)'을 실행한다.
- 결과 값을 DBeaver의 아래 질의와 대조한다.
  ```sql
  SELECT * FROM ml.decision WHERE stack_key = '<굴뚝>' ORDER BY measured_at DESC LIMIT 2;
  ```
