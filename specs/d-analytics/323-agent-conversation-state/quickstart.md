# Quickstart — Spec 323 확인 방법

모델 호출은 모두 로컬 브릿지(파일 응답)로 한다. Bedrock 호출 없음, 비용 0.

## 1. 서버 시험 (시험용 임시 DB, 55433)
```bash
# 저장소 규칙: 사용자 DB(55432)는 쓰지 않는다. 임시 컨테이너를 55433에 띄우고 끝나면 지운다.
cd services/dashboard-agent
TEST_PG_PORT=55433 TEST_PG_PASSWORD=<임시값> .venv/Scripts/python.exe -m pytest -q
```
확인할 것(새 시험):
- 운영 로그인으로 두 턴 → 두 번째 요청에 엉뚱한 `history`를 넣어도 모델 입력의 직전 대화가 서버 기록과 같다(SC-003).
- 다른 사용자의 대화 id → 새 대화 id가 돌아오고 남의 기록을 쓰지 않는다(SC-002).
- 같은 대화 id로 동시에 두 요청 → 턴 번호가 겹치거나 빠지지 않는다.
- DB 쓰기를 실패하게 해도 답이 나온다(SC-004).
- `AUTH_DISABLED=1` → 저장 0건, 지금처럼 `history`로 이어진다(SC-006).
- 순위 → "1위 굴뚝" → "처음에 본 굴뚝"이 저장된 `shown`·`recent_targets`로 맞는 대상을 쓴다.

## 2. 10턴 데모 다시 돌리기 (새로고침 섞기)
- 바탕화면 `대화이어가기_데모_10턴_20261202.md`의 시나리오를 저장 켠 상태로 돌리고, 4턴·8턴 뒤에 "새로고침"(화면 보관에서 되살리기)을 흉내 낸다.
- 10턴 모두 데모와 같은 대상을 쓰면 통과(SC-001).

## 3. 화면 시험
```bash
cd smokestack-guard-web-v2 && npx vitest run src/agent
```
- 대화 id가 sessionStorage에 남고 새로고침 뒤 말풍선이 되살아난다. 다른 sub면 지운다. "새 대화"·로그아웃에 지운다. 큰 시계열은 저장하지 않는다.

## 4. 운영 적용 순서 (사람)
1. `python run_dashboard_load.py migrate --dry-run` → 013·014만 새로 적용되는지 확인 → `migrate`
2. 에이전트 서버 배포(스위치 `AGENT_CONVERSATION_STORE` 기본 켜짐). 문제가 있으면 `0`으로 바꿔 예전 동작으로 되돌린다.
3. 화면 배포. 로그인 후 두 턴 → 새로고침 → 이어지는지 확인. RDS에서 `SELECT count(*) FROM app.message`가 늘어나는지 본다.
