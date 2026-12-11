# 5장 — 서비스: 결과를 보이게 (A·D)

## 서비스 인프라 (spec 009, PR #54, 11-17)

```
사용자 ─ Route 53 ─ CloudFront ─┬─ S3 (화면, OAC)
                                └─ ALB ─ EC2 ASG (dashboard-api · dashboard-agent, Docker/ECR)
                                            └─ RDS PostgreSQL (obs · ref · ml · app)
로그인: Cognito (Google) + 초대 코드        배포: GitHub Actions OIDC → ECR → SSM image-tag → deploy.sh
```

- 스택 분리: `tms-foundation`(Route 53·OIDC·비용 알림) / `tms-network`(VPC·NAT) / `tms-serving`(ACM·CloudFront·S3·Cognito) / `tms-database`(RDS·배스천) / `tms-app`(ECR·ASG·ALB·배포 역할).
- 비용: 6차 멘토(11-18) 추정 월 약 $220 → **dev 구성 하루 약 $5~8**(NAT 1·서버 1), 시연 전 demo 구성(Multi-AZ·NAT 2·서버 2)로 전환. 📌 시연 비용 숫자.
- 인프라 선택 (노션 A 서비스 인프라·service-env):
  - **off / dev / demo** 세 구성을 스크립트 하나로 맞춤(켤 때 network→database→app, 끌 때 반대). 하루 off 약 $0.05 / dev 약 $5 / demo 약 $8. 처음 크레딧 $200이라 시간당 요금 자원(NAT·ALB·RDS·EC2·배스천)은 평소 꺼 둠.
  - NAT vs VPC 엔드포인트: 필요한 엔드포인트를 다 만들면 월 $110 이상이라 NAT.
  - RDS를 끌 땐 '중지'가 아니라 마지막 스냅샷 남기고 삭제 — 중지는 7일 뒤 자동으로 다시 켜짐.
  - ALB 유휴 시간 120초(에이전트 답이 길어서), ASG 상태 검사는 EC2 기준, ECR 태그 변경 불가(IMMUTABLE)라 이전 이미지로 바로 되돌림.
  - DB 접속: 사람은 배스천 SSH 터널, 서버·Lambda는 IAM 인증(비밀번호 없음), 관리자 비밀번호는 Secrets Manager 30일 교체.
- Google 로그인 + 초대 코드 (spec 013, PR #68) — 비용 때문에 아무나 못 들어오게(8차 멘토 11-24).

## 대시보드용 RDS 적재 (spec 012, PR #63, 11-20)

- 문제: Silver는 하루 단위라 대시보드가 **전날만** 보였다 (7차 멘토 11-19).
- 해결: Bronze(`_SUCCESS` 스냅샷)에서 **30분마다** 바로 RDS `obs`로 + 03:00 매일 요약. C의 Silver 규칙을 그대로 import → 숫자가 Silver와 같다.
- 측정값 없는 칸은 0이 아니라 **null + 상태 번호**. RDS는 복사본이라 `backfill`로 언제든 다시 만든다.
- 왜 RDS (노션 D RDS 요청 11-18): 에이전트가 "전국 최고·평균·날짜별 ppm"을 물을 때마다 S3를 훑는 건 비용·시간 모두 안 맞음. 대화 기억도 Redis 대신 같은 PostgreSQL(우리 규모에 충분, 추가 비용 0).
- 스키마 (노션 A RDS 스키마): `ref`(사업장 909·굴뚝 2,925, 이름 이력으로 사업장 코드 연결 2,918/2,925) · `obs`(30분 측정값·일일 요약) · `ops`(적재 기록) · `ml`(판정 복사본) · `app`(대화·즐겨찾기). 에이전트·화면은 원본 표 대신 **시멘틱 레이어 뷰**만 봐서 조회 코드가 조건을 빠뜨려도 틀린 값이 안 나옴.
- null을 고집한 이유: 상태 문구가 온 칸이 진짜 0보다 많다(NOx 기준 6배) → 0으로 넣으면 평균이 틀어짐.
- 굴뚝 키는 원본 이름 조합(`시도|사업장|번호`), 사업장 코드는 읽을 때 붙임 → 매핑이 늦거나 틀려도 관측이 사라지지 않음.
- 최근 4시간 원본을 키 기준 UPSERT → 늦게 들어오거나 고쳐진 값도 반영, 두 번 돌려도 바뀐 행 0.
- 숫자: RDS 백필 약 366만 행(21일, 18분 44초), 30분 적재 1회 32,567행 13초, 11-15 Silver와 행 수·상태·값 합계 일치, 뷰 **2.9초 → 80ms** (A 포트폴리오 12-04).
- 물질 7종 뒤 (노션 A [포트폴리오] DB): 관측 표 686만 → **1,144만 행, 3.19GB**. 조회 전국 55ms, 굴뚝 하나 0.1초. 41일 백필은 날짜 범위를 3개로 나눠 약 1시간 → 25분. 저장 공간 자동 확장 상한 100GB.
- 물질 7종 확장(spec 023, PR #133, 12-09): 관제 48칸 `/api/day`는 NOx·SOx만 유지(응답 1.66배 방지), 나머지 5종은 굴뚝 하나를 열 때만.

## 화면 (D → A)

| 시기 | 무엇 | PR |
|---|---|---|
| 11-20 | A: 첫 화면(실시간 그래프·사이렌·마스코트) | #69·70 |
| 11-21 | **D: React 관제 화면 + 대시보드 API** (+17,152줄, 웹 시험 687개) — 다크·라이트, 네이버 지도, 즐겨찾기·공지 | #77 |
| 12-02 | 화면 저장소 분리(UI CI/CD 따로) → v2 → **v3** (`SungChul23/smokestack-guard-web-v3`) | #95 |
| 12-07~ | A가 화면(v3) 직접 담당. v3 시험 894개 통과 | v3 저장소 |
| 12-08 | **AI 예측 API** `GET /api/forecasts/latest` (spec 021) | #128·129 |

- v3 스택: React 18 + TypeScript + Vite, zustand, framer-motion, react-oidc-context(Cognito), react-markdown, Vitest + Testing Library.
- 📌 v3 화면 구성(관제·AI 예측·CCTV·에이전트·리포트) 캡처.

## 📌 그림
- 서비스 아키텍처 (위 상자 그림을 정식 아키텍처로)
- 대시보드 적재 경로 (Bronze → 30분 Lambda → RDS obs, 03:00 요약)
