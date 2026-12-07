# Specification Quality Checklist: 굴뚝 연기 실시간 탐지 시연 — 결과 릴레이 방식

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-12-07
**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs)
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic (no implementation details)
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- 요구사항(FR)에는 도구 이름을 넣지 않았다. 배경과 Clarifications에는 결정 근거로 도구 이름(yt-dlp, streamlink, YouTube embed)과 `LOGIN_REQUIRED` 확인 결과를 기록으로만 남겼다.
- AWS 저장 경로, 업로드 권한, API 라우트, 기록 형식의 구체적인 모양은 `/speckit-plan`과 contracts에서 정한다(Assumptions에 담당만 적음).
- 열린 확인 사항(명확화 표시 대신 Assumptions에 기본값으로 둠): 작업자 PC에서 YouTube 라이브 수신이 되는지 실측 필요, S07 전환 시점은 spec 104 결과에 따름, RTMP 추가 송출은 회신 대기.
- 2026-12-07 개정: FrisseWind 재배포·표시 허가에 따라 분석 화면(FR-013~015, SC-008, Q4)을 추가하고 작업자 CPU 측정값(Q5)을 넣었다. 재검토 결과 위 항목 모두 그대로 통과. 허가의 공개 대상·보관 조건은 plan에서 허가 내용으로 확인한다(그 전에는 회원 전용).
- 2026-12-07 개정 3: 회원 전용(Q8), 시청 시에만 송출(FR-016, SC-009, Q9), plan에 넘길 기본값(Q10: S07 conf 0.15, 30fps, 업로드 주기, S3 저장, 경보 사진 30일, 24시간 분석 목표)을 넣었다. 재검토 결과 모두 통과.
- 2026-12-07 개정 2: 화면을 "원본 + 분석 화면 두 개"에서 **박스를 그린 분석 영상 한 화면**으로 바꿨다(FR-002·004·007·013~015, SC-008, Q4). 로컬 수신 성공(Q6)과 IVS가 YouTube 차단과 무관함(Q7)을 기록했다. 재검토 결과 모두 통과. 송출 서비스는 Assumptions에 "IVS 예정, plan에서 확정"으로 두었다.
