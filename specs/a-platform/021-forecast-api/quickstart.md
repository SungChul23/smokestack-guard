# Quickstart: AI 예측 화면 실데이터 연결 (021)

## 1. 로컬 시험 (AI 가능)

```bash
cd services/dashboard-api
uv run --no-project --with-editable '.[dev]' pytest -q          # 전체 (기존 + test_forecasts.py)
uv run --no-project --with-editable '.[dev]' pytest -q tests/test_forecasts.py
```

기대: 전부 통과(SC-006). `test_forecasts.py`는 조립 함수(원천 행 → 응답), 직전 채점 표, 정렬, 빠진 굴뚝 수, 라우트(로그인·빈 결과·캐시)를 본다.

## 2. 운영 DB 조회 계획 확인 (사람, 배스천 psql)

라우트가 쓰는 조회가 시각 한 점 인덱스로만 도는지 본다. `:t`는 최신 판정 시각.

```sql
SELECT max(measured_at) AS t FROM ml.decision WHERE item = 'nox' \gset
EXPLAIN (ANALYZE, BUFFERS)
SELECT stack_key, item, model_id, "values"->>'threshold', history_cohort
FROM ml.prediction WHERE measured_at = :'t' AND slot IN ('nox_clf','sox_clf');

EXPLAIN (ANALYZE, BUFFERS)
SELECT stack_key, item, rank, feature, value, value_unit, contribution
FROM ml.explanation WHERE measured_at = :'t' AND slot IN ('nox_clf','sox_clf') AND rank <= 3;

EXPLAIN (ANALYZE, BUFFERS)
SELECT o.stack_key, o.item, o.actual_entry_60m, o.actual_max_ratio_60m, p."values"->>'entry_pred_60m'
FROM ml.v_decision_outcome o
LEFT JOIN ml.prediction p
  ON p.measured_at = o.measured_at AND p.stack_key = o.stack_key AND p.item = o.item
 AND p.slot = o.item || '_clf'
WHERE o.measured_at = :'t'::timestamp - interval '60 minutes';
```

기대: 모두 `Index Scan`/`Index Cond: (measured_at = ...)`, `Seq Scan` 없음, 각 수십 ms.

**결과 (2026-12-08, 운영 DB, 배스천):** 라우트와 같은 모양의 4개 조회를 실행했다(DBeaver에서도 되게 `\gset` 대신 서브쿼리로 최신 시각을 넣음).

| 조회 | 행 | 계획 | 실행 | 버퍼(hit) |
|---|---|---|---|---|
| ① 판정(NOx·SOx) | 4,074 | 1.13ms | 3.84ms | 3,580 |
| ② 분류 예측(NOx 시각) | 2,538 | 0.18ms | 3.52ms | 2,276 |
| ③ 근거 1~3위 | 7,614 | 2.55ms | 11.78ms | 2,715 |
| ④ 직전 채점(60분 전) | 3,925 | 3.69ms | 105.06ms | 44,512 |
| 합계 | | 7.55ms | 124.19ms | 53,083 |

- 모두 메모리(hit)에서 읽었고 판정·예측·근거는 수 ms다.
- ④는 결과 뷰가 행마다 그 뒤 60분 실측을 찾아 가장 무겁지만, 새 회차마다 서버당 한 번(잠금 안)만 돈다. 지금은 바꾸지 않는다. 회차 계산 전체가 1초를 넘기면 ④를 따로 캐시하거나 019 저장 단계에서 채점을 미리 써 두는 것을 검토한다.

## 3. 배포 뒤 확인 (사람)

API 배포는 기존 CI(main 머지 → 이미지 → ASG 갱신)다. 인프라 변경 없음.

1. 브라우저 개발자 도구(로그인 상태)에서 `/api/forecasts/latest` 응답: `as_of`가 최근 1시간 안, `forecasts` 약 4,000행, 전송 크기(압축) 기록(SC-004).
2. 서버 로그(OpenSearch 또는 CloudWatch `tms-api`)에서 요약 한 줄: `rows`, `dropped_no_site`, `ms`. 첫 요청 ms와 두 번째 요청 ms 기록(SC-003).
3. **대조(SC-001)** — 화면에서 고른 굴뚝 3곳의 `stack_key`로:

```sql
SELECT d.stack_key, d.item, d.measured_at, d.stage, d.rule,
       round(d.ratio_pct::numeric,1) ratio, round(d.entry_prob_60m::numeric,3) prob,
       round(d.pred_ratio_60m::numeric,1) pred, p.model_id, p."values"->>'threshold' thr
FROM ml.decision d
LEFT JOIN ml.prediction p ON p.measured_at = d.measured_at AND p.stack_key = d.stack_key
 AND p.item = d.item AND p.slot = d.item || '_clf'
WHERE d.measured_at = (SELECT max(measured_at) FROM ml.decision WHERE item = d.item)
  AND d.stack_key IN ('<굴뚝1>', '<굴뚝2>', '<굴뚝3>')
ORDER BY 1, 2;
```

화면의 단계·진입 확률·예상 비율이 3곳 모두 같으면 통과.

**결과 (2026-12-08 13:03, 배포 `29fe240`):**

| 항목 | 값 |
|---|---|
| 응답 | 토큰 없음 401, 회원 토큰 200 |
| 행 | 4,074 (중복 0, 모두 기준 시각 11:30), 사업장 정보 없어 빠진 굴뚝 2 |
| 크기 | 압축 전송 174KB, 원본 2.5MB (SC-004 300KB 이하) |
| 시간(네트워크 포함) | 첫 요청 0.70초, 두 번째 0.22초(캐시). 서버 계산 로그 `ms` 480 |
| 분포 | 정상 2,710 · 판단 보류 1,201 · 주의 96 · 경고 56(이 중 `model_entry` 21) · 위험 6 · 초과 5. 확률 없음 1,532 |
| 계산 시각·기준 시각 | `generated_at` 12:52, `as_of` 11:30 → 기준 시각은 계산 때 이미 82분 전. 지연 기준을 `generated_at` 70분으로 바꾼 근거(research R8) |

대조용 굴뚝(위 SQL의 `IN`에 넣는다): `광주광역시|초당환경(유)|1`(초과), `전라남도|씨이케이여수(주)|1`(위험), `충청북도|㈜에이스침대 제1공장|1`(경고·`model_entry`), `전라남도|㈜포스코 광양제철소|91`(정상, SOx).

## 4. 화면(v3) 연결 (AI Studio)

API가 운영에 올라간 뒤, 프롬프트 파일(`E:\Downloads\v3-forecast-api-connect-prompt.md`, implement 단계에서 작성)을 AI Studio에 넣는다. 요점:

- 운영: `fetchStackForecasts(accessToken)`가 `${API_BASE}/api/forecasts/latest` 호출 → 묶음(`as_of`·`generated_at`·`rules_version`·`forecasts`) 반환. 미리보기: 지금처럼 샘플
- 실패·`forecasts: []` → 예측 영역 "AI 예측 준비 중"(샘플 금지, SC-002). 나머지 화면 정상
- `지금 − generated_at > 70분`(없으면 `as_of` 150분) → "AI 예측 지연 · 기준 HH:MM"(SC-005)
- `history_ratio`는 `/api/day`의 같은 화면 키(`{site_id}:{stack_no}`)에서 최근 6칸 비율로 채움
- 예상 비율은 NOx·SOx 같은 모양 + "참고값(판정에 쓰지 않음)" 설명
- 근거는 한글 이름표, 분류 기여도는 방향만
- 건드리지 않음: `.github/`, `.gitattributes`, `package.json`, `src/preview/mode.ts`

push 뒤 변경 목록 확인 → CI → v3 첫 운영 배포(수동 Run workflow) → §3 대조.

## 5. 지연 표시 확인 (사람, 선택)

추론 예약을 끄지 않고 확인하려면: 화면 시험(vitest)에서 `as_of`를 2시간 전으로 둔 응답으로 "AI 예측 지연"이 보이는지 본다. 운영에서는 추론이 실제로 멈췄을 때만 보인다.
