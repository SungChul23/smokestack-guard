# ops-dashboard — 팀 운영 현황판 (A, spec 020)

팀(A·B·C·D·E)과 멘토가 매일 보는 **운영 현황판**이다. AGENTS.md의 역할별 한 줄 미션을 KPI로 만든다. 도구는 AWS Quick Sight이고, 데이터셋은 모두 SPICE로 가져온다.

| 화면 | 보는 사람 | 보는 것 |
|---|---|---|
| 관제 화면 + 에이전트 (D) | 서비스 사용자 | 지금 위험한 굴뚝, 질문, 리포트 |
| 로그 검색 화면 (014) | 팀 | 사건 하나하나(로그·오류·실행), 보관 14일 |
| **운영 현황판 (이 폴더)** | 팀, 멘토 | 지표의 추이(일·주 단위), 기간 제한 없음 |

| 탭 | 담당 | 데이터 | 갱신 |
|---|---|---|---|
| 모델 | E | RDS 뷰 `ml.v_ops_model_score`·`v_ops_coverage`·`v_ops_cases` | 30분 증분 |
| 플랫폼·비용 | A | RDS 뷰 `ml.v_ops_stage`·`v_ops_run`, Athena `tms_ops.cost_daily` | 30분 증분 / 매일 |
| 수집 | B | Athena `tms_ops.collect_daily` | 매일 |
| 데이터 계약 | C | Athena `tms_ops.pipeline_run` | 매일 |
| 에이전트 | D | Athena `tms_ops.agent_daily` | 매일 |

현황판은 **읽기만** 한다. 판정·예측·저장은 각 파이프라인이 한다. 설계: [spec 020](../../specs/a-platform/020-team-ops-dashboard/spec.md).

```
RDS ml.* ──(뷰 5개, 011)──▶ tms_ops_reader(읽기 전용) ──VPC 연결──▶ Quick 데이터셋 5개 ─┐
원본 S3 실행 기록·서버 로그·비용·연기 라이브(기록 버킷·IVS 지표) ──▶ tms-ops-collect(매일 10:00) ──▶ 현황판 버킷 JSONL      ├─▶ 현황판
                                         Glue tms_ops ──Athena tms-ops──▶ Quick 데이터셋 4개 ─┘
```

| 파일 | 역할 |
|---|---|
| `baseline.sql` | 현황판 숫자와 대조할 기준선 SQL (숫자만, 사업장명 없음) |
| `definition/` | 분석·대시보드 정의 코드(build.py)와 배포 명령(deploy.py), 정의 검사 시험 |
| `../ops-collect/` | 요약 수집 Lambda (B·C·D·비용 → JSONL) |
| `../dashboard-load/migrations/011_ops_views.sql` | 뷰 5개 + 읽기 전용 계정 |
| `../../infra/stacks/tms-ops-dashboard/` | VPC 연결, 비밀 껍데기, 데이터 소스 2개, 데이터셋 9개, 갱신, 수집 Lambda, 현황판 버킷, Glue·Athena |

## 적용 순서

**사람**이 한다(AGENTS.md). PowerShell은 `infra/stacks/…`에서 `terraform plan` 결과를 보고 apply한다.

1. `tms-network` plan·apply → 보안 그룹 `tms-quick` + 규칙 3개만 추가되는지 본다
2. 마이그레이션 011 → `python run_dashboard_load.py migrate --dry-run`으로 `011_ops_views`만 나오는지 본 뒤 `migrate`
3. `tms-ops-dashboard` plan·apply (`data_source_enabled = false`, 기본값) → VPC 연결·역할·비밀 껍데기·수집 Lambda·현황판 버킷·Glue·Athena. VPC 연결이 `AVAILABLE`이 될 때까지 기다린다
4. 비밀번호 넣기 (아래, `ops-reader-password` 명령)
5. Quick 콘솔에서 Secrets Manager 접근 허용 (아래 "콘솔 단계" 1)
6. `tms-ops-dashboard` apply (`-var data_source_enabled=true` 또는 tfvars) → 데이터 소스 2개, 데이터셋 9개, 갱신 예약. 첫 가져오기가 돈다
7. 지난 기록 채우기: `aws lambda invoke --cli-read-timeout 900 --function-name tms-ops-collect --cli-binary-format raw-in-base64-out --payload '{"from":"2026-11-19","to":"<어제>"}' out.json` (에이전트는 14일 안만 다시 만들 수 있다) → Quick에서 Athena 데이터셋 4개를 "지금 새로 고침"
8. `baseline.sql`로 대조 → 콘솔에서 분석·대시보드 (아래 "콘솔 단계" 2)

## 비밀번호 넣기

값은 **저장소·터미널·문서 어디에도 남기지 않는다.** `migrate`와 같은 터널·같은 관리자 접속으로, 명령 하나가 비밀번호를 만들어 DB와 비밀에 같이 넣는다(값은 출력하지 않음).

```bash
# 터미널 1: 배스천 터널 (migrate 때와 같음)
ssh -i tms-bastion.pem -L 5433:<db_host>:5432 ec2-user@bastion.smokestack-guard.store
# 터미널 2: services/dashboard-load
python run_dashboard_load.py ops-reader-password --dry-run
python run_dashboard_load.py ops-reader-password
```

비밀번호를 바꿀 때도 같은 명령을 다시 실행한다(새 값으로 DB와 비밀을 함께 맞춤). 자동 교체는 걸지 않았다(DB와 비밀이 어긋나면 현황판이 끊긴다). 바꾼 뒤에는 Quick 데이터셋을 "지금 새로 고침"으로 연결을 확인한다.

## 콘솔 단계

1. **Secrets Manager 허용** (데이터 소스보다 먼저): Quick 오른쪽 위 사용자 아이콘 → Manage Quick → Security & permissions → "AWS Quick access to AWS resources" Manage → AWS Secrets Manager → `tms/ops-dashboard/db-reader` 선택 → 저장. `aws-quicksight-secretsmanager-role-v0` 역할이 생긴다
2. **분석·대시보드 "팀 운영 현황판"은 콘솔에서 만들지 않는다.** `definition/`에서 배포한다(research R13):
   ```bash
   cd services/ops-dashboard/definition
   ../../dashboard-load/.venv/bin/python deploy.py --dry-run   # out/definition.json, 시트 6(B는 수집·연기 라이브 두 탭, R16)
   ../../dashboard-load/.venv/bin/python deploy.py             # 분석 → 대시보드 새 버전 → 게시
   ```
   콘솔에서 고친 내용은 다음 배포에서 덮어써진다. 아래는 탭별 내용(build.py에 있음)
   - 모델: 계산 필드 재현율 `ifelse(sum(tp)+sum(fn)=0, NULL, sum(tp)/(sum(tp)+sum(fn)))`, 정밀도 `ifelse(sum(tp)+sum(fp)=0, NULL, sum(tp)/(sum(tp)+sum(fp)))`, 회차당 헛경보 `sum(fp)/distinct_count(measured_at)`. NULL이면 "계산 불가" 문구. KPI 카드 → 날짜·모델별 추이 → 커버리지(이유별) → 사례 표(`case_type`)
   - 플랫폼·비용: 실행 수·소요 시간·판단 보류 비율, 매개변수 "예약 켜짐 시작일"(기대 회차 = 날짜 수 × 48), 서비스별 일 비용, 월 누계 vs $200
   - 수집: 누락률 KPI(목표 ≤ 1%, 넘으면 "목표 미달" 글자+색), 날짜별 누락률
   - 데이터 계약: 실측·합성별 실행 결과, 검사 통과·위반, 행 수·중복 키
   - 에이전트: 질문 수·차단 수·오류·응답 시간 p95 (102 배포 전이면 "기록 없음")
   - 기간 지표는 **합계로** 계산한다(회차별 비율을 평균내지 않는다). 색만으로 구분하지 않고 글자도 같이 쓴다
3. 대시보드로 게시

## 백업

콘솔에서 만든 화면을 저장소에 남긴다(spec 020 research R10).

```bash
aws quicksight start-asset-bundle-export-job --aws-account-id 952900391026 --region ap-northeast-2 \
  --asset-bundle-export-job-id ops-$(date +%Y%m%d%H%M) --export-format QUICKSIGHT_JSON --include-all-dependencies \
  --resource-arns arn:aws:quicksight:ap-northeast-2:952900391026:dashboard/<대시보드 ID>
aws quicksight describe-asset-bundle-export-job --aws-account-id 952900391026 --region ap-northeast-2 \
  --asset-bundle-export-job-id <위 ID> --query DownloadUrl --output text   # 5분 안에 받는다
```

받은 묶음을 `bundle/`에 풀고, 비밀번호·이메일·비밀 값이 없는지 확인한 뒤 커밋한다.

## 운영

- **요금**: 30일 Enterprise 체험 뒤에는 사용자당 월 $40 + 계정당 월 $250(Amazon Q in Quick 기본료로 보임). 예산 알림 `tms-quick`(`tms-foundation`, 월 $1)이 첫 청구를 알린다. **체험 종료 전에 계속 쓸지 정한다.**
- **초대**: 작성자 1~2명(A·E), 나머지 팀원·멘토는 보기 역할. 그때 IAM 사용자 관리자를 만들고 변수 `quick_admin_user_name`을 바꿔 apply한 뒤 루트의 관리 권한을 내린다(research R11).
- **RDS가 꺼진 동안**(`rds_enabled = false`): RDS 데이터셋 갱신이 실패하고 마지막 값이 보인다. 다시 켜면 따라잡는다(2일 넘게 꺼졌으면 전체 갱신 한 번).
- **수집 Lambda 실패**: 알람 → `tms-collector-alerts`. 같은 날짜로 다시 실행하면 덮어쓴다(멱등). 에이전트 요약만 14일 제한이 있다.
- **뷰·테이블 칸을 바꿀 때**: 마이그레이션·Glue 테이블(Terraform)·데이터셋(`data_sets.tf`·`athena_data_sets.tf`)·`contracts/ops-datasets.md`를 같이 고친다.
