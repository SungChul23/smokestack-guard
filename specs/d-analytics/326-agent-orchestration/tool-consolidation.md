# 도구 대정리 (12-06): 같은 사실은 도구 하나로

> 저장점: 이 문서를 넣은 커밋. 이 방향이 아니면 이 커밋으로 돌아온다.

## 원칙

같은 사실(같은 표·같은 계산)을 여러 도구가 조각내 갖고 있으면 모델이 '어느 조각인지' 맞혀야 한다. Haiku는 여기서 낱말이 겹치는 쪽으로 빠진다.
사실 하나 = 도구 하나, 무엇을 볼지는 칸 하나. 실행 층(조회 함수·카드)은 그대로 두고 모델 도구는 번역만 한다.
근거: 빈 칸 현황·기준 대비 현황으로 합친 뒤 '가동중지·자주 끊긴·공백' 3문항이 Haiku에서 처음 맞았다(11가지 도구 배치 조합으로는 못 고침).

## 데이터·판정 도구 21 → 7

| 새 도구 | 묶는 것 | 고를 칸 |
|---|---|---|
| values 측정값 | value · margin · rank · site_view · compare | 대상, measure(지금·평균·최대·최소·중앙값·표준편차·기준 대비 %·여유·가장 높던 시각), 여러 곳이면 direction·top_n(없으면 전부), 비교 상대(period_b·name_b) |
| over_time 시간에 따른 모양 | trend · hour_pattern | shape(흐름·0~23시) |
| limit_status 기준 대비 | limit_status · signal | look(지금·기간 중·횟수·지속·새로), group_by(지역별·사업장별 세기), condition(초과·근접) |
| data_quality 자료 상태 | empty_cells · first_seen · device_suspect · status_help | focus(빈 칸·이유·자료 시작·이상 단서·상태 코드 뜻) |
| overview 한눈에 | stack_summary · site_info | show(상태·정보) |
| find 찾기 | find | query |
| ai_judgment AI 판정 | decision_status · forecast | view(상태·이유), 여러 곳이면 top_n |

모델 목록에서 뺌: month_card · complaint · region_compare(운영 질문에 없음. 물으면 미지원 + 카드).
그대로: search_law(법령 Agent), again · last_basis · cannot · request_form.
판정 Agent는 데이터 Agent에 합친다(분야 = 데이터·법령).

## 칸 겹침 정리

- 기준 대비 %: value의 measure=ratio와 rank의 metric=ratio → measure 하나.
- 기준 N% 이상: limit_status의 condition·threshold와 filter.ratio_min → limit_status 쪽만.
- 지역: scope=region과 filter.region → scope 쪽만(filter에는 region_not만 남김).
- 기간 칸 7개는 그대로(하나로 합친 실험에서 Haiku가 기간을 비움).

## 진행

묶음마다 번역 → 시험 → 연결 → 문장, 묶음마다 커밋. 옛 도구 이름은 Agent가 내도 받는다(별칭, 모델에게는 안 보임).
