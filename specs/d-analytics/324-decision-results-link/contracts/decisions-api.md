# 계약: GET /api/decisions (dashboard-api)

로그인한 회원만 쓸 수 있다(CurrentUser). 굴뚝별 물질별 최신 판정을 준다.

```json
{
  "as_of": {"nox": 1764761400000, "sox": 1764761400000},
  "items": {
    "100:1": {
      "nox": {"stage": "경고", "rule": "current_warn", "prob": 0.64, "ratio": 83.1, "at": 1764761400000},
      "sox": {"stage": "정상", "rule": "normal", "prob": 0.01, "ratio": 12.0, "at": 1764761400000}
    }
  },
  "rules_version": "v1"
}
```

- 키는 `/api/day`와 같은 화면 키(`사업장id:굴뚝번호`)다. 사업장에 연결되지 않은 굴뚝은 뺀다.
- `as_of`는 물질마다 최신 `measured_at`(epoch ms, KST)이다. 그 시각의 행만 준다.
- `prob`·`ratio`가 없으면 null이다(0으로 채우지 않음).
- 캐시: 키는 (nox·sox 최신 시각)이고 TTL은 3600초다(`_cached`).
- 판정이 하나도 없으면 `{"as_of": {}, "items": {}, "rules_version": null}`을 준다. 404가 아니다(화면은 배지만 안 그린다).
