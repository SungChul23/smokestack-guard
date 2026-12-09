# Contract: 대시보드 API 물질 확장

인증·캐시·오류 형식은 기존과 같다(Cognito 토큰, `{code, message}`).

## GET /api/day (모양 그대로)

- 물질은 **NOx·SOx만**이다. 바뀌는 것은 서버 내부 조회(물질 조건 추가)뿐이고 응답은 바이트 단위로 같아야 한다.

## GET /api/series

### 요청

| 인자 | 필수 | 값 | 기본 |
|---|---|---|---|
| `stack` | ✔ | 화면 굴뚝 키 `site_id:code` | — |
| `items` | | 쉼표 구분 물질 코드, 1~7개. 예 `tsp,hcl` | `nox,sox` |

- 7개 밖의 코드, 빈 값, 중복만 있는 값 → `400 {"code": "bad_item", "message": "모르는 물질: …"}`
- 순서는 무시하고 물질 고정 순서로 정렬한다(캐시 키도 정렬된 목록).

### 응답 (기존 모양 + 칸 1개)

```json
{
  "times": [1765238400000, "..."],
  "stacks": {
    "S0123:1": {
      "tsp": ["3.1", null, "미수신", "..."],
      "tspLimit": "20",
      "hcl": ["..."],
      "hclLimit": "15"
    }
  },
  "measured_items": ["nox", "tsp", "hcl"]
}
```

- `stacks.<키>.<물질>`·`<물질>Limit`: 지금 NOx·SOx와 같은 규칙(값 문자열, 상태 문구, null).
- 요청한 물질에 행이 하나도 없으면 그 물질 칸은 전부 null이고 `<물질>Limit`은 null이다. 고른 물질 모두 행이 없으면 지금처럼 404 `no_data`.
- **`measured_items`**(새 칸): 그 굴뚝이 재는 물질(data-model §4), 고정 순서. 요청한 `items`와 무관하게 늘 준다. 화면은 이 목록으로 물질 선택지를 만든다.
- 화면은 모르는 칸을 무시하므로 옛 화면에도 안전하다.

### 성능 약속

- 조회는 기본 키 앞부분(`stack_key`, `item`)으로 고른 물질만 읽는다.
- `measured_items`는 물질마다 한 행 존재 확인(7번의 인덱스 탐색)이다.
- 최신 시각 + 굴뚝 + 물질 목록으로 캐시(기존 `MAX_CACHED_SERIES` 안에서).

## 400 예시

- `items=pm10` → `bad_item`
- `items=` → `bad_item`
