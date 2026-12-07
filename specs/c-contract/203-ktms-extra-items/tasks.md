# Tasks: K-TMS ML-ready에 CO·HCl·TSP 추가

- [x] T001 `KTMS_EXTRA_ITEMS`, `items_for` 추가, pandas 거름 변경 `src/smokestack_guard/silver/ml_ready.py`
- [x] T002 Spark `normalize`에 출처 반영 `services/tms-silver/ml_ready_spark.py`
- [x] T003 테스트: 실측은 5개 물질, 합성은 nox·sox, 기존 K-TMS 테스트의 비대상 물질을 nh3로 바꿈
- [x] T004 계약 문서 반영(008 `data-model.md`, `ktms-tables.md`)
- [x] T005 CI에서 `test_glue_ktms_ml_ready.py` 등 통과 확인 (PR #91 머지, 11/27)
- [x] T006 머지 후 재배포(완료 11/27 12:58 KST), 일일 갱신 시간·크기 확인: 11/28·11/29 정상(Silver 108·101초, ML-ready 161·146초). 11/30 03:00은 공단 공개 중단으로 입력 없음 실패. 복구 후 첫 정상 갱신 12/1 03:00 성공(Silver 106초, ML-ready 156초, 계약 검사 통과, 11/30 195,482행→ML-ready 149,116행, co·hcl·nox·sox·tsp 5개 물질 확인, 중복 키 0)
- [x] T007 재계산 완료: 10/30~11/26 `ml_ready` 4개 실행 성공(11/27 13:41~14:10 KST), 열·행 수·규칙 검증 통과
- [x] T008 도은 님께 `item_code` 필터와 새 물질 전달 (2026-11-27)
