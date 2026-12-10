# 팀 · 일하는 방식

## 팀 (공개 저장소 — 실명 대신 역할·GitHub 아이디)

| 담당 | GitHub | 역할 | 한 줄 미션 | 커밋* |
|---|---|---|---|---:|
| A | `SungChul23` | 플랫폼·AWS·통합 (+ 12-07부터 화면 v3·예측 API) | 모두가 같은 환경에서, AWS든 대체 경로든 끊김 없이 돌게 한다 | 301 |
| B | `olchangiagi` | 수집·Bronze·Kafka·합성·연기 CCTV | 놓친 데이터는 다시 못 받는다 — 누락을 1% 이하로 | 40 |
| C | `gjfeel4512` | 데이터 계약·Silver·Iceberg | 모두가 같은 약속(계약)으로 데이터를 읽고 쓰게 한다 | 53 |
| D | `jaeyan42` | 분석·화면·에이전트·RAG | 결과를 보이게, 설명되게 한다 | 155 |
| E | `doeun-1202` | 판정·AI 경고·MLOps | 규칙과 모델을 같은 조건에서 정직하게 비교한다 | 36 |

\* 전체 브랜치, 머지 커밋 제외, 12-10. 같은 사람의 다른 작성자 이름(A의 한글 이름 설정, `gjfeel4512-creator`)은 합침. 커밋 수는 일하는 방식(작은 커밋 vs 큰 커밋)이 달라 기여량 비교가 아님 — README에는 넣지 않는 것을 권장.

📌 실명 표기 여부는 팀원 동의 후 결정.

## 일하는 방식

- **Spec Kit (v1.2.5)**: 새 기능·스택·데이터 계약 변경은 `spec → plan → tasks → implement`. 역할별 폴더와 번호 대역(A 001–100, B 101–200, C 201–300, D 301–400, E 401–500). PR에 spec·plan·tasks와 코드를 함께, 리뷰어는 spec.md부터.
- **AGENTS.md**: 사람과 AI 에이전트(Claude Code·Codex)가 같은 규칙을 읽음. 규칙은 이 파일에서만 고침. 원칙은 `.specify/memory/constitution.md`.
- **AI 에이전트 안전선**: `terraform apply/destroy/import/state`, `git push/merge/...` 금지(`.claude/settings.json` deny로 강제). 플랜만 보여 주고 사람이 실행. AWS 과금 작업은 사람이.
- **브랜치**: GitHub 이슈 → "Create a branch" 이름 그대로, PR 본문 `Closes #N`. `main` 보호(승인 1명).
- **CODEOWNERS**: 폴더별 담당 리뷰.
- **비밀값**: SSM SecureString 사람 등록, 코드·문서·커밋 어디에도 값 없음.
- **협업 도구**: GitHub Issues·PR, Notion(회의록·실험 기록·포트폴리오), Slack, Google Drive.
- 멘토 미팅 주 1~2회(10-28 ~ 12-03, 11회), 중간 발표 11-19, 최종 발표 12-17.

## 저장소 구조 (요약)

```
infra/stacks/   16개 스택 (업무 단위로 독립 apply)
infra/modules/  raw-archive, scheduled-collector
services/       수집·누락률·EDA·Silver·RDS 적재·추론·로그·현황판·RAG·가드·API·에이전트
k_tms_synthetic*/  합성 생성기 (B)
smoke-video-analysis/  연기 영상 분석 (B)
specs/          a-platform · b-collection · c-contract · d-analytics · e-ml
```
화면: 별도 저장소 `SungChul23/smokestack-guard-web-v3`
