# Implementation Plan: 연기 라이브 시연 인프라 (독립 스택)

**Branch**: `118-a-연기-라이브-시연-인프라-ivs기록-버킷작업자-iamapi-권한-독립-스택-022-116` | **Date**: 2026-12-07 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/a-platform/022-smoke-live-infra/spec.md`

## Summary

B의 연기 라이브 시연(spec 105)에 필요한 AWS 자원을 **새 Terraform 스택 `tms-smoke-live`** 하나로 만든다: IVS 비공개 채널 + 재생 공개 키, 기록 버킷(사진 30일·시청 신호 1일), 작업자 IAM 사용자, 기존 API 서버 역할에 붙이는 인라인 정책, API 설정값(SSM String 5개), 영상 예산 $50.
기존 스택은 고치지 않는다. 권한은 016처럼 `tms-app-server`에 별도 정책으로 붙이고(R1), 설정값은 서버가 배포 때 환경 변수로 읽는 `/tms/app/config/`에 둬 B의 원래 요청(환경 변수)을 그대로 충족한다(R2). 송출 키는 데이터 소스로 읽지 않아 상태 파일에 남지 않는다(R3).

## Technical Context

**Language/Version**: Terraform `~> 1.15.0`(실행 1.15.8), AWS provider `~> 6.0`(설치 6.74)

**Primary Dependencies**: AWS IVS(저지연), S3, IAM, SSM Parameter Store, AWS Budgets

**Storage**: S3 버킷 `smokestack-vision-live-952900391026`(새로), 상태 `stacks/tms-smoke-live/terraform.tfstate`

**Testing**: `terraform fmt -recursive`·`validate`(에이전트), `plan` 확인과 quickstart의 권한·송출 시험(사람)

**Target Platform**: 서울 리전(ap-northeast-2). Budgets는 전역 서비스지만 같은 provider로 만든다

**Project Type**: 인프라 스택 1개(코드 없음)

**Performance Goals**: 해당 없음(성능 목표는 B spec 105: 영상 지연 5초, 경보 5초)

**Constraints**: 기존 스택 수정 금지(#106 미머지), 비밀값은 사람이 콘솔·CLI로, AI는 apply 금지, 원본 버킷 무관

**Scale/Scope**: 채널 1, 버킷 1, 사용자 1, 정책 2, SSM 5(+사람 2), 예산 1

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 판정 | 근거 |
|---|---|---|
| I. 수집 연속성 | ✅ | 수집 Lambda·스케줄·원본 버킷을 건드리지 않는다. 새 버킷만 쓴다(SC-005). |
| II. 비밀값 비공개 | ✅ | 송출 키·재생 비밀 키는 사람이 SecureString으로 넣고 Terraform은 이름만. 송출 키 데이터 소스를 쓰지 않아 상태에도 없다(R3). 접근 키는 스택이 만들지 않는다(R7). 출력에 비밀 없음. |
| III. 코드로 만들고 적용은 사람이 | ✅ | 모든 자원은 Terraform, plan·apply는 사람. 키 쌍·비밀값·접근 키도 사람(quickstart). |
| IV. 데이터 계약 우선 | ✅ | 경로는 B 계약을 그대로 쓰고, 이 스택이 B에게 주는 것은 [contracts/smoke-live-infra-interface.md](contracts/smoke-live-infra-interface.md)에 먼저 정했다. |
| V. 같은 조건의 정직한 비교 | — | 모델 비교 없음. |
| VI. 설명 가능한 결과 | — | 판정 없음. |

**설계 뒤 재점검**: 위반 없음. 권한은 경로 단위 최소 범위(data-model §3).

## Project Structure

### Documentation (this feature)

```text
specs/a-platform/022-smoke-live-infra/
├── spec.md
├── plan.md              # 이 파일
├── research.md          # R1~R9
├── data-model.md        # 자원·경로·권한·SSM·변수·출력
├── quickstart.md        # 사람 실행 순서(키 쌍 → apply → 비밀값 → 접근 키 → 시험)
├── contracts/
│   └── smoke-live-infra-interface.md   # B(작업자·API)에게 주는 것
├── checklists/requirements.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
infra/stacks/tms-smoke-live/
├── backend.tf           # key = stacks/tms-smoke-live/terraform.tfstate
├── versions.tf          # required_version, provider, default_tags(stack = tms-smoke-live)
├── variables.tf         # playback_public_key, alert_email, ivs_budget_usd
├── channel.tf           # aws_ivs_channel, aws_ivs_playback_key_pair
├── bucket.tf            # 버킷, 공개 차단, 소유권, 암호화, 수명 주기
├── worker.tf            # aws_iam_user + 인라인 정책
├── api_access.tf        # data aws_iam_role tms-app-server + aws_iam_role_policy tms-smoke-live-api
├── config.tf            # aws_ssm_parameter String ×5 (/tms/app/config/smoke-live-*)
├── budget.tf            # aws_budgets_budget tms-smoke-live-ivs
├── outputs.tf           # channel_arn, ingest_url, playback_url, bucket, worker_user
├── README.md            # 무엇·왜·사람 작업 순서(quickstart 요약)
└── .terraform.lock.hcl  # init 뒤 커밋
AGENTS.md                # 저장소 구조·S3 경로 규칙 한 줄씩
```

**Structure Decision**: 스택 하나. 모듈로 뺄 재사용이 없다(채널·버킷 모두 1개). 파일은 016 `tms-rag`처럼 하는 일별로 나눈다.

## 의존·순서

1. 키 쌍(사람) → 2. plan·apply(사람) → 3. 비밀값 2개(사람) → 4. 작업자 접근 키(사람) → 5. 권한·송출 시험 → 6. B에게 값 전달 → 7. B의 API PR 배포 뒤 환경 변수 확인.
- #106 머지와 무관하다. 머지 뒤 `tms-app`을 다시 적용해도 `tms-smoke-live-api` 정책은 남는다(R1) — 그때 plan에서 한 번 더 확인한다.

## 바깥에 알릴 것

- **B**: 설정은 환경 변수 `SMOKE_LIVE_*`로 온다(R2, 이슈 초안의 "SSM에서 읽기"는 정정). `events/` 쓰기 권한 포함 확인. 서명은 기존 `pyjwt[crypto]`.
- **이슈 #118**: 설정 경로를 `/tms/app/config/smoke-live-*`로 바꾼 것을 코멘트로.

## Complexity Tracking

위반 없음.
