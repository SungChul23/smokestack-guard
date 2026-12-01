# tms-inference — 추론 파이프라인 틀 (A, spec 019)

30분마다 실측 K-TMS 최신 값으로 피처를 만들고, 채워진 모델 슬롯의 SageMaker 서버리스 엔드포인트를 부르고, **규칙 파일로 최종 판정**을 내려 저장한다. **추론 로직(`inference.py`)은 이 폴더에 없다.** E가 작성해 결과 버킷 `code/<버전>/`에 올리고, Terraform 변수로 위치만 넘긴다.

```
예약(:20·:50, 처음 꺼짐) → 상태 머신 tms-inference
  ① precheck  수집기 상태 vs 추론 상태 → 새 데이터 없으면 종료
  ② features  Bronze 최근 4시간 → C to_silver → C to_inference_features(PR #61)
              → 기준 시각의 nox·sox 전부(데이터 부족·상태 이상 포함) → gold/features/
  ③ invoke    활성 슬롯 엔드포인트 호출(없으면 건너뜀) → 응답 원문 gold/predictions/
              모델은 확률·예측값·설명만 돌려준다
  ④ decide    규칙 파일(rules.json)로 최종 판정 → gold/decisions/
              정상·주의·경고·위험·초과·판단 보류 + 이유(규칙 이름)·규칙 버전·모델 버전
  ⑤ save      RDS ml.* 저장, 단계가 오른 굴뚝만 알림 대상 (VPC)
  → 단계 변경 SNS → state/latest.json 기록
```

결과 버킷: `smokestack-tms-inference-952900391026` (`gold/`가 정본, RDS `ml`은 복사본).

| 파일 | 역할 |
|---|---|
| `common.py` | S3 JSON 읽고 쓰기, run_id, gold 경로, 요약 로그, 단계 순서 |
| `precheck.py` · `features.py` · `invoke.py` · `decide.py` · `save.py` | Lambda 5개 (진입점 `handler`) |
| `rules.json` | 판정 규칙. 위에서부터 처음 맞는 규칙으로 정한다. **내용(임계값·구간·순서)은 E가 PR로 바꾼다** |

피처 단계는 `services/dashboard-load/load.py`(012 Bronze 읽기)와 `services/tms-silver/ktms_pipeline.py`를 zip에 함께 넣고, C 규칙은 레이어로 받는다. 같은 규칙을 이 폴더에 다시 만들지 않는다.

## 서빙 이미지

서버리스 엔드포인트는 켜질 때 라이브러리를 설치할 수 없어서(research R16) AWS sklearn 1.9-0에 xgboost를 미리 넣은 이미지를 쓴다. 저장소 `tms-inference-serving`(ecr.tf)은 태그를 덮어쓸 수 없으므로 다시 만들면 새 태그(`-r3` …)로 올리고 `variables.tf`의 `sklearn_image_uri`를 바꾼다.

```bash
cd services/tms-inference/serving-image
aws ecr get-login-password --region ap-northeast-2 | docker login --username AWS --password-stdin 366743142698.dkr.ecr.ap-northeast-2.amazonaws.com
aws ecr get-login-password --region ap-northeast-2 | docker login --username AWS --password-stdin 952900391026.dkr.ecr.ap-northeast-2.amazonaws.com
docker build --platform linux/amd64 --provenance=false --sbom=false \
  -t 952900391026.dkr.ecr.ap-northeast-2.amazonaws.com/tms-inference-serving:<태그> .
docker push 952900391026.dkr.ecr.ap-northeast-2.amazonaws.com/tms-inference-serving:<태그>
```

`--provenance=false --sbom=false`가 없으면 OCI index로 올라가 SageMaker가 거부한다.

## 시험

```bash
cd services/tms-inference
../dashboard-load/.venv/bin/python -m pytest -q
```

가짜 S3·가짜 엔드포인트 응답으로 규칙만 본다. 실제 확인은 [quickstart](../../specs/a-platform/019-inference-pipeline/quickstart.md).

## 피처 대조 (quickstart §5, SC-003)

같은 기준 시각의 피처가 학습 테이블과 같은지 본다. 학습 테이블은 매일 03:00에 최근 2일을 계산하므로 **전날 기준 시각**의 실행 파일로 비교한다.

1. 결과 파일을 내려받는다: `aws s3 cp s3://smokestack-tms-inference-952900391026/gold/features/dt=<날짜>/<run_id>.json.gz .`
2. Athena(`tms_silver2`)에서 같은 시각을 조회한다.

```sql
SELECT stack_code, item_code,
       ratio_pct, headroom_pct, ratio_lag_30m, ratio_lag_60m, ratio_lag_90m, ratio_lag_120m, ratio_lag_150m,
       ratio_diff_30m, ratio_diff_60m, ratio_acceleration, ratio_rolling_mean_1h, ratio_rolling_mean_3h,
       ratio_rolling_std_3h, ratio_rolling_max_3h, ratio_range_3h, ratio_slope_3h, rise_count_3h,
       hour_sin, hour_cos, month_sin, month_cos, day_of_week
FROM tms_silver2.ktms_ml_ready
WHERE measured_at = TIMESTAMP '<as_of, 예: 2026-11-29 13:30:00>'
  AND item_code IN ('nox', 'sox')
  AND feature_valid
ORDER BY stack_code, item_code
LIMIT 50
```

3. 결과 CSV와 파일의 `rows[].features`를 `stack_key = stack_code`, `item = item_code`로 맞춰 22개 칸을 비교한다(소수 6자리). `inference_eligible = true`인 행 10개 이상이 모두 같아야 한다.

## 관련 문서

- 멘토 자료 비교·결정 근거: [research.md R0](../../specs/a-platform/019-inference-pipeline/research.md)
- 엔드포인트 요청·응답 약속(A ↔ E): [contracts/inference-endpoint.md](../../specs/a-platform/019-inference-pipeline/contracts/inference-endpoint.md)
- 표·파일·규칙 파일 모양: [data-model.md](../../specs/a-platform/019-inference-pipeline/data-model.md)
