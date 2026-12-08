# Research: 연기 라이브 시연 인프라 (022)

2026-12-07. 근거는 저장소 코드와 AWS provider 6.74 스키마(`terraform providers schema -json`)를 직접 확인한 것, 나머지는 B의 spec 105 research(브랜치 116).

## R1. 독립 스택과 기존 API 서버 역할에 권한 붙이기

- **결정**: 새 스택 `infra/stacks/tms-smoke-live/`가 기존 역할 `tms-app-server`를 이름으로 찾아(`data "aws_iam_role"`) **인라인 정책 하나**(`tms-smoke-live-api`)만 붙인다.
- **근거**: 지식 기반 스택(016, `tms-rag/agent_access.tf`)이 같은 방식으로 `tms-rag-retrieve`를 붙여 운영 중이다. `tms-app`은 자기 정책 `tms-app-server`만 `aws_iam_role_policy`로 관리하고, `inline_policy` 블록·`aws_iam_role_policies_exclusive`를 쓰지 않는다(2026-12-07 grep). 그래서 #106 머지 뒤 `tms-app`을 다시 적용해도 이 정책은 지워지지 않는다.
- **대안**: `tms-app`에 권한 추가(B 원안) — main 기준 적용 시 화면 배포 역할이 web-v2로 되돌아가는 문제(#106 미머지)로 기각.

## R2. API 설정값 전달: 기존 설정 경로 → 환경 변수

- **결정**: 설정값을 `/tms/app/config/smoke-live-*` String 파라미터로 둔다.
- **근거**: API·에이전트 서버는 배포(CI)·부팅 때 `server-user-data.sh`가 `/tms/app/config` 아래 파라미터를 전부 읽어 `<이름 대문자, - → _>` 환경 변수로 컨테이너에 넣는다. 서버 역할은 `/tms/app/*` 읽기 권한이 이미 있다. 따라서 B가 처음 요청한 "서버 환경 변수"가 `tms-app` 수정 없이 그대로 된다. 016도 같은 경로(`/tms/app/config/rag-knowledge-base-id`)를 쓴다.
- **결과 환경 변수**: `SMOKE_LIVE_BUCKET`, `SMOKE_LIVE_PREFIX`, `SMOKE_LIVE_CHANNEL_ARN`, `SMOKE_LIVE_PLAYBACK_URL`, `SMOKE_LIVE_PLAYBACK_KEY_PARAM`.
- **주의**: 값은 다음 API 배포부터 들어간다. B의 API PR이 머지되면 배포되므로 순서상 문제없다. 에이전트 서버에도 같은 변수가 들어가지만 쓰지 않는다(비밀 아님).
- **대안**: 별도 경로 `/tms/smoke-live/config/*` + API가 실행 중 SSM 조회(이슈 #118 초안) — 추가 권한·코드가 필요해 기각. 이슈 본문과 B 메시지는 이 결정으로 정정한다.

## R3. 송출 키를 상태 파일에 남기지 않는다

- **결정**: `aws_ivs_channel`만 만들고 `data "aws_ivs_stream_key"`는 쓰지 않는다. 사람이 CLI로 송출 키를 화면에 띄우지 않고 바로 SSM SecureString `/tms/smoke-live/ivs-stream-key`에 넣는다.
- **근거**: provider 스키마에서 `aws_ivs_channel`의 속성은 `arn`, `authorized`, `ingest_endpoint`, `latency_mode`, `name`, `playback_url`, `recording_configuration_arn`, `type`뿐이고 송출 키가 없다. 송출 키 값(`value`)은 데이터 소스 `aws_ivs_stream_key`에만 있다. 데이터 소스를 쓰지 않으면 상태 파일에 키가 남지 않는다(원칙 II).
- **대안**: 데이터 소스로 읽어 `aws_ssm_parameter`에 넣기 — 상태에 평문이 남고 AGENTS.md "aws_ssm_parameter로 값을 넣지 않는다"에 어긋나 기각.

## R4. 재생 키 쌍

- **결정**: 사람이 `openssl`로 ECDSA P-384 키 쌍을 만든다. 공개 키 PEM은 변수 `playback_public_key`로 받아 `aws_ivs_playback_key_pair`로 등록하고, 비밀 키 PEM은 SSM SecureString `/tms/smoke-live/playback-private-key`에 사람이 넣은 뒤 로컬 파일을 지운다.
- **근거**: IVS 비공개 재생 토큰은 ES384 JWT이고 검증용 공개 키를 계정에 등록한다. `aws_ivs_playback_key_pair`는 `public_key`(필수)만 받는다. 공개 키는 비밀이 아니므로 변수·상태에 있어도 된다. 콘솔의 "키 쌍 만들기"는 비밀 키를 AWS가 만들어 내려 주는 방식이라, 키가 브라우저 다운로드 폴더를 거친다 — openssl 쪽이 경로가 짧다.
- **서명 라이브러리**: dashboard-api에 `pyjwt[crypto]`가 이미 있어 ES384 서명이 된다(새 패키지 없음, B 메시지와 일치).
- **주의**: 공개 키 변수는 여러 줄 PEM이다. 저장소에 tfvars를 커밋하지 않으므로 `TF_VAR_playback_public_key`(PowerShell `Get-Content -Raw`)로 넘긴다. 공개 키 파일은 저장소 밖에 둔다.

## R5. 채널 설정

- **결정**: `type = "BASIC"`, `latency_mode = "LOW"`, `authorized = true`, `recording_configuration_arn` 비움(녹화 없음), 이름 `tms-smoke-live`.
- **근거**: B research R1·R2. BASIC은 원본을 그대로 전달하고(변환 없음) 가장 싸다. B 송출은 720p·2.5 Mbps CBR로 BASIC 입력 한도 안이다(B 확인, 한도를 넘으면 채널이 입력을 끊으니 시험 송출에서 확인).
- **수신 주소**: 작업자는 `rtmps://<ingest_endpoint>:443/app/` + 송출 키로 보낸다. `ingest_endpoint`는 출력으로 준다.

## R6. 기록 버킷과 권한 범위

- **결정**: 버킷 `smokestack-vision-live-952900391026`, 접두어 `smoke-live/`. 공개 차단, 소유권 강제(ACL 끔), SSE-S3, 버전 관리 없음. 수명 주기는 `smoke-live/snapshots/` 30일, `smoke-live/control/viewers/` 1일 두 규칙만.
- **작업자 쓰기 경로**: B 계약 `contracts/s3-layout.md`의 작업자 쓰기 경로 `status/`, `runs/`, `events/`, `snapshots/`. B 요청 목록에는 `events/`가 빠져 있었으나 계약에 있으므로 넣고 B에게 확인한다.
- **목록 권한**: `s3:ListBucket`은 버킷 단위라 `s3:prefix` 조건으로 좁힌다 — 작업자는 `smoke-live/control/viewers/`, API는 `smoke-live/`.
- **복호화**: 작업자는 `kms:Decrypt`(키 `*`, 조건 `kms:ViaService = ssm.ap-northeast-2.amazonaws.com`, `kms:ResourceAliases = alias/aws/ssm`) — `tms-app`과 같은 모양. API 서버 역할에는 이미 있다.
- **대안**: 원본 버킷 `smokestack-tms-raw-…`에 경로로 두기 — 원본 버킷 수명 주기 금지 규칙 때문에 사진 30일 삭제를 둘 수 없어 기각(B 제안과 같음).

## R7. 작업자 IAM 사용자

- **결정**: `aws_iam_user` `tms-smoke-live-worker` + 인라인 정책. 접근 키(`aws_iam_access_key`)는 만들지 않는다 — 사람이 콘솔/CLI로 발급해 작업자 PC 프로필에만 둔다(상태에 비밀 키가 남지 않게).
- **근거**: 작업자는 AWS 밖(개인 PC)이라 역할을 맡을 수 없다. IAM Roles Anywhere는 인증서 관리가 필요해 시연 규모에 과하다.
- **교체**: 90일. 끊을 때는 키 비활성화 → 삭제.

## R8. 영상 비용 예산

- **결정**: 이 스택에 `aws_budgets_budget` `tms-smoke-live-ivs`, 월 $50(변수 `ivs_budget_usd`), `cost_filter Service = "Amazon Interactive Video Service"`, 실제 비용 80%·100% 메일, 크레딧·환불 제외(`tms-foundation`과 같은 방식).
- **근거**: `tms-foundation`을 고치지 않는다(R1). 서비스 필터 이름이 틀리면 예산이 0으로 보이므로, 첫 송출 다음 날 Cost Explorer에서 서비스 이름을 확인한다(quickstart). Quick 예산(#106)도 이름이 바뀐 적이 있어 같은 확인을 한다.

## R9. 화면(후속, 이 spec 밖)

- v3 CCTV 탭의 재생기는 **IVS 공식 웹 플레이어(amazon-ivs-player)로 정한다(2026-12-07).** 채널을 LOW로 만든 저지연(약 2~5초)은 공식 플레이어에서 나오고, hls.js 같은 일반 HLS 재생기는 약 6~15초 늦어 경보 표시와 영상이 어긋난다. 패키지·Vite 설정 없이 IVS 스크립트를 실행 중에 불러오며 버전은 정확히 고정한다. 화면 작업 때 CloudFront 응답 헤더에 CSP가 있으면 IVS 재생 도메인(`*.live-video.net`)과 플레이어의 wasm·worker를 허용해야 한다. 2026-12-07 `tms-serving`에 CSP 설정은 없다(grep). 이 spec에서는 바꾸지 않는다.
