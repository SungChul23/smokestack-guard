# 계약: Agent별 규칙과 도구 정의 (spec 326)

모델에게 보이는 글 전부다. **정본은 코드 `services/dashboard-agent/app/orch/prompts.py`다.** 이 문서는 2026-12-04에 그 코드에서 뽑았다.
- 바꾸면 이 문서와 `tests/test_orch.py`(길이 시험)를 함께 고친다.
- 고치기 전과 뒤에 같은 15문항으로 비교한다(quickstart).

## 호출마다 모델이 받는 글 (규칙 + 도구 정의, 지금 단일 경로 30,868자 대비)

| 호출 | 글자 수 |
|---|---|
| Supervisor | 343자 (1.1%) |
| 데이터 Agent | 3,245자 (10.5%) |
| 판정 Agent | 2,401자 (7.8%) |
| 법령 Agent | 534자 (1.7%) |
| 일반 Agent(안전망) | 3,754자 (12.2%) |

12-04 보강(research 11 R2)으로 데이터 Agent는 10%를 조금 넘는다.

## 맥락

- 맥락 블록은 지금 단일 경로와 같다: 현재 시각, [날짜표], 즐겨찾기, 직전 대화, [직전 대상], [본 대상 순서], [다시 본 표].
- 첫 사용자 메시지로 모든 Agent에 같이 들어간다.
- Supervisor는 질문 글만 받는다.

## Supervisor

```
질문의 분야를 고른다(여럿 가능): data 측정값·수신·순위·사업장, decision AI 판정·단계·예측, law 기준·의무·절차·처분·용어, video 영상, other 모름.
```
도구: `route(d: [data|decision|law|video|other] 배열, 필수)`

## 데이터 Agent

```
도구만 고른다. 답 문장은 시스템이 쓴다. 글로 되묻지 않는다.
- 값은 도구로만. 말 안 한 이름·날짜·지역은 비운다(기본값 있음).
- 대상: 질문 속 이름·범위 > [직전 대상] > 없으면 request_form.
- '2위·세 번째'는 [보여 준 대상] 순번, '처음 본'은 [본 대상 순서] 순번의 이름을 name에.
- 날짜는 [날짜표]에서 고른다. '지금'은 period=latest.
- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass.
- 범위 말 없는 목록은 전국. 막연하면 stack_summary. 기간 말 있으면 value+mean.
- 묻는 것이 둘이면 함께 부른다('초과한 곳 + 빈 값' → attention + reception).
- 'N위·첫 번째 굴뚝의 X'는 목록 도구 + then{tool: X, pick: N, period·measure: 그 말대로}.
- 이름을 말했으면 find 없이 그 도구 name에. 사업장 굴뚝들(비교·전부)은 site_view.
```
도구:
- `q`: tool은 attention, rank, reception, value, trend, margin, last_ok, stack_summary, gaps, site_view, site_info, find, status_help
  - 공통 칸: scope, name, region, period, date, pollutant, then{tool, pick, period, measure, pollutant}
  - 데이터 칸: measure, condition, threshold, direction, top_n, view, query
- `request_form(card, known)`
- `pass()`

## 판정 Agent

```
도구만 고른다. 답 문장은 시스템이 쓴다. 글로 되묻지 않는다.
- 값은 도구로만. 말 안 한 이름·날짜·지역은 비운다(기본값 있음).
- 대상: 질문 속 이름·범위 > [직전 대상] > 없으면 request_form.
- '2위·세 번째'는 [보여 준 대상] 순번, '처음 본'은 [본 대상 순서] 순번의 이름을 name에.
- 날짜는 [날짜표]에서 고른다. '지금'은 period=latest.
- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass.
- 주의·경고·위험·판단 보류는 AI 단계. 목록·예측은 forecast, 굴뚝 하나는 decision_status.
- '왜'는 view=cause.
```
도구:
- `q`: tool은 decision_status, forecast. 칸은 공통 칸과 view, top_n
- `request_form`
- `pass()`

## 법령 Agent

```
질문 중 기준·의무·절차·기한·처분·조치·용어 뜻 부분만(나머지는 다른 Agent) 법령·고시 용어 구로 search_law에. 그런 부분이 있으면 글로 설명하지 말고 꼭 부른다. 말 안 한 조항·수치는 넣지 않는다. 내 분야가 하나도 없으면 pass.
```
도구: `search_law(query, pollutant)`, `pass()`

## 일반 Agent (안전망: 분류 실패·넘기기)

규칙: 공통(넘기기 줄 제외) + 데이터 + 판정 + 법령, 그리고 범위 밖·욕설·준비 중 안내 한 줄.
도구: `q`(데이터·판정 15개), `search_law`, `request_form`

## 서버가 하는 일 (모델에게 보이지 않음, `app/orch/graph.py`)

- **풀기:** `q(tool=X, …)`를 기존 `X(…)` 호출로 푼다. 뒤의 호출 검사(`check_calls`), 실행, 답 작성은 지금 그대로다.
- **채우기(`normalize`):**
  - 빠진 scope: 이름에 번호·굴뚝이 있으면 stack_named, 아니면 site_named. 지역이 있으면 region, 그 밖은 national.
  - date만 있으면 period=date. 단 그 도구에 date 칸이 있을 때만이다.
  - date 칸이 없는 도구에 어제·오늘 날짜가 오면 yesterday·today로 바꾼다.
  - 폼의 missing 기본값을 채운다.
  - 도구에 없는 칸은 버린다.
- **한 번 더 고르기:** 이름 찾기(find)를 실행한 Agent에게만 결과를 주고 1회 더 고르게 한다.
- **넘기기:** pass면 일반 Agent 1회.
- **유출 검사:** Agent 규칙 글을 옮긴 답도 막는다.
- **꼭 도구 고르기(toolChoice any):** Supervisor와 분야 Agent의 첫 고르기·재시도는 도구나 pass 중 하나를 꼭 고른다. 일반 Agent와 find 뒤 한 번 더는 글 답도 된다(12-04 실측: 법령 Agent가 글로만 답함).
